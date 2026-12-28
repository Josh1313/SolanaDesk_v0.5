"""Deliberately artificial scenarios: functional checks, NOT market evidence."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from .core import Tick

def ticks():
    start=datetime(2026,1,1,0,0,tzinfo=timezone.utc)
    def tick(i,token,price,momentum=5,**kwargs):
        base=Tick(str(i),(start+timedelta(seconds=i*10)).isoformat(),token,token,'synthetic',price,500000,60000,momentum,True,True,True,.15,True,'synthetic',True)
        return replace(base,**kwargs)
    return [
        tick(1,'DEMO-A',1),tick(2,'DEMO-B',1),tick(3,'DEMO-C',1,mint_revoked=False),
        tick(4,'DEMO-D',1,holder_fraction=None),tick(5,'DEMO-A',1.25,0),
        tick(6,'DEMO-B',.90,0),tick(7,'DEMO-A',1.10,0),
        tick(8,'DEMO-E',1),tick(9,'DEMO-E',.91,0),
        tick(10,'DEMO-F',1,volume_h1=100)]
