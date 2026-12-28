"""Frozen EUR/USD reference for simulation accounting; not a currency forecast."""
import xml.etree.ElementTree as ET
from urllib.request import urlopen
from datetime import date
import math
URL='https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml'
def reference():
    with urlopen(URL,timeout=12) as response:
        root=ET.fromstring(response.read())
    for cube in root.iter():
        if 'time' in cube.attrib:
            day=date.fromisoformat(cube.attrib['time'])
            if not 0<=(date.today()-day).days<=10: raise ValueError('Reference rate stale')
            for rate in cube:
                if rate.attrib.get('currency')=='USD':
                    value=float(rate.attrib['rate'])
                    if math.isfinite(value) and value>0: return value,day.isoformat()
    raise ValueError('No USD reference rate')
