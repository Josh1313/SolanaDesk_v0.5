"""Public Solana address monitoring only. No signing or transaction methods."""
from datetime import datetime,timezone
from .market import get,RPC,LEGACY
BASE58='123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
TOKEN_2022='TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'
ALLOWED={'getBalance','getTokenAccountsByOwner'}

def valid_pubkey(address):
    if not isinstance(address,str) or not 32<=len(address)<=44 or any(x not in BASE58 for x in address):
        return False
    n=0
    for ch in address:n=n*58+BASE58.index(ch)
    leading=len(address)-len(address.lstrip('1'))
    return leading+(n.bit_length()+7)//8==32

def rpc(method,params):
    if method not in ALLOWED: raise ValueError('Only public balance reads are supported.')
    body=get(RPC,{'jsonrpc':'2.0','id':1,'method':method,'params':params})
    if body.get('error') or 'result' not in body:raise ValueError('RPC read failed.')
    return body['result']

def amount_text(raw,decimals):
    digits=str(raw)
    if decimals==0:return digits
    digits=digits.zfill(decimals+1)
    return digits[:-decimals]+'.'+digits[-decimals:]

def watch(address):
    if not valid_pubkey(address): raise ValueError('Enter a valid Solana public address (not a private key).')
    report={'address':address,'network':'mainnet-beta','as_of':datetime.now(timezone.utc).isoformat(),
            'native_sol':None,'tokens':[],'errors':[],'slots':{}}
    try:
        r=rpc('getBalance',[address,{'commitment':'finalized'}])
        amount=r['value']
        if not isinstance(amount,int) or isinstance(amount,bool) or amount<0:raise ValueError('Invalid balance')
        report['native_sol']=amount_text(amount,9);report['slots']['native']=r['context']['slot']
    except Exception:report['errors'].append('Native SOL balance unavailable')
    for program,label in [(LEGACY,'SPL Token'),(TOKEN_2022,'Token-2022')]:
        try:
            r=rpc('getTokenAccountsByOwner',[address,{'programId':program},{'encoding':'jsonParsed','commitment':'finalized'}])
            grouped={};invalid=0
            for row in r['value']:
                try:
                    account=row['account'];data=account['data'];info=data['parsed']['info'];ta=info['tokenAmount']
                    mint=info['mint'];raw=int(ta['amount']);decimals=ta['decimals']
                    if account['owner']!=program or data['parsed']['type']!='account' or info['owner']!=address or not valid_pubkey(mint):
                        raise ValueError()
                    if not isinstance(decimals,int) or isinstance(decimals,bool) or not 0<=decimals<=255 or not 0<=raw<2**64:
                        raise ValueError()
                    if raw==0:continue
                    rec=grouped.setdefault(mint,{'mint':mint,'amount_raw':0,'decimals':decimals,
                                            'program':label,'accounts':0,'frozen_accounts':0})
                    if rec['decimals']!=decimals:raise ValueError()
                    rec['amount_raw']+=raw;rec['accounts']+=1
                    rec['frozen_accounts']+=int(info.get('state')=='frozen')
                except Exception:invalid+=1
            if invalid:report['errors'].append(f'{label}: {invalid} accounts could not be parsed')
            for rec in grouped.values():
                rec['quantity']=amount_text(rec['amount_raw'],rec['decimals'])
                rec['amount_raw']=str(rec['amount_raw'])
                report['tokens'].append(rec)
            report['slots'][label]=r['context']['slot']
        except Exception:report['errors'].append(label+' balances unavailable')
    report['tokens'].sort(key=lambda row:(row['program'],row['mint']))
    report['complete']=not report['errors']
    return report
