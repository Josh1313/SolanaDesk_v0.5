"""Optional, bounded advisory model. Never provides wallet access or order authority."""
import json, os
from urllib.request import Request, urlopen
from .core import signal_name

PROVIDERS={
    'openai':('https://api.openai.com/v1/chat/completions','OPENAI_API_KEY','max_completion_tokens'),
    'deepseek':('https://api.deepseek.com/chat/completions','DEEPSEEK_API_KEY','max_tokens'),
}
SYSTEM=("You are a conservative paper-trading research reviewer. "
        "Only evaluate the numerical snapshot. No tools, orders, financial instructions, "
        "token names or external context. Return exactly JSON {\"decision\":\"ALLOW\"} "
        "or {\"decision\":\"VETO\"}. Evaluate the selected paper hypothesis. Trend seeks sustained gains, recovery seeks a rebound after a dip. "
        "A negative hourly return may be expected in a pullback or recovery; assess the optional five-minute and six-hour context. Veto if evidence is weak. "
        "ALLOW merely allows a deterministic simulator to consider a candidate.")

SHADOW_SYSTEM=("You are a diagnostic reviewer of a rejected PAPER research snapshot. "
               "Do not give buy/sell signals or financial recommendations. You cannot override safety gates. "
               "Explain data quality or signal uncertainty in one short sentence. Return JSON exactly with "
               "assessment (INSUFFICIENT_EVIDENCE, WEAK_SIGNAL or RESEARCH_ONLY) and detail (at most 220 characters).")

def _request(t,c,api_key=None,shadow=False):
    endpoint,key_name,limit=PROVIDERS[c.llm_provider]
    key=api_key if api_key is not None else os.environ.get(key_name)
    if not key: return None,'MISSING_KEY'
    # Do not transmit token names, account balances, private keys or wallet addresses.
    evidence={'signal':signal_name(c.strategy,t.momentum_h1),'volume_h1_usd':t.volume_h1,'liquidity_usd':t.liquidity,
              'strategy':c.strategy,'momentum_h1_percent':t.momentum_h1,
              'momentum_m5_percent':t.momentum_m5,'momentum_h6_percent':t.momentum_h6,
              'holder_fraction':t.holder_fraction,
              'mint_revoked':t.mint_revoked,'freeze_revoked':t.freeze_revoked,
              'lp_protected':t.lp_protected,'transfer_clear':t.transfer_clear,
              'sell_quote_available':t.sellable}
    if shadow:
        evidence['purpose']='REJECTED_SNAPSHOT_DIAGNOSTIC_ONLY'
        evidence['strategy']=c.strategy
        evidence['security_status']=(t.evidence or {}).get('security_status','not_reached')
        evidence['quote_status']=(t.evidence or {}).get('quote_status','not_reached')
    body={'model':c.llm_model,'messages':[{'role':'system','content':SHADOW_SYSTEM if shadow else SYSTEM},
                {'role':'user','content':json.dumps(evidence)}],
          'response_format':{'type':'json_object'},limit:128}
    if c.llm_provider=='openai': body['store']=False
    try:
        req=Request(endpoint,data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        with urlopen(req,timeout=12) as res: result=json.load(res)
        choice=result['choices'][0]
        if choice['finish_reason']!='stop': return None,'INVALID_RESPONSE'
        answer=json.loads(choice['message']['content'])
        return answer,None
    except Exception:
        # Never log an API exception, URL, response body or credentials.
        return None,'PROVIDER_ERROR'


def review(t,c,api_key=None):
    answer,error=_request(t,c,api_key)
    if error:return error
    if isinstance(answer,dict) and set(answer)=={'decision'} and answer['decision'] in ('ALLOW','VETO'):
        return answer['decision']
    return 'INVALID_RESPONSE'

def review_shadow(t,c,api_key=None):
    """Diagnostic output never returned to the decision pipeline."""
    answer,error=_request(t,c,api_key,shadow=True)
    if error:return error,None
    if not isinstance(answer,dict) or set(answer)!={'assessment','detail'}:
        return 'INVALID_RESPONSE',None
    assessment,detail=answer['assessment'],answer['detail']
    if assessment not in ('INSUFFICIENT_EVIDENCE','WEAK_SIGNAL','RESEARCH_ONLY') or not isinstance(detail,str):
        return 'INVALID_RESPONSE',None
    detail=' '.join(detail.split())
    if not 1<=len(detail)<=220:return 'INVALID_RESPONSE',None
    # Provider output is untrusted display text, never an instruction or used by the executor.
    return assessment,detail
