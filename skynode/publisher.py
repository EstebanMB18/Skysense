"""SkyNode Raspberry Pi: DHT11 + BMP280 + optional A7 GPS, HTTP ingestion.
SIMULATE=1 works without Raspberry Pi. GPS simulation is opt-in and local-only.
"""
import json, os, time, uuid, random, urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit

API_BASE=os.getenv('SKYSENSE_API_BASE','http://localhost:8080/api/v1').rstrip('/')
KEY=os.getenv('INGEST_API_KEY','')
STATION=os.getenv('STATION_ID','SKY-001')
SIMULATE=os.getenv('SIMULATE','0')=='1'
SIMULATE_GPS=os.getenv('SIMULATE_GPS','0')=='1'
INTERVAL=max(5,int(os.getenv('INTERVAL_SECONDS','30')))
DHT_PIN=int(os.getenv('DHT_GPIO_PIN','4'))
I2C_ADDR=int(os.getenv('BMP280_I2C_ADDRESS','0x76'),0)

def read_sensors():
    if SIMULATE:
        return round(22+random.uniform(-1,1),2),round(60+random.uniform(-4,4),2),round(1013+random.uniform(-2,2),2)
    import board, adafruit_dht, adafruit_bmp280
    # Board GPIO4 is the default; configure a different GPIO via DHT_GPIO_PIN.
    pin=getattr(board,f'D{DHT_PIN}')
    if not hasattr(read_sensors,'dht'):
        read_sensors.dht=adafruit_dht.DHT11(pin,use_pulseio=False)
        read_sensors.bmp=adafruit_bmp280.Adafruit_BMP280_I2C(board.I2C(),address=I2C_ADDR)
    return read_sensors.dht.temperature,read_sensors.dht.humidity,read_sensors.bmp.pressure

def post(path,data):
    if not KEY: raise RuntimeError('INGEST_API_KEY is required')
    req=urllib.request.Request(API_BASE+path,data=json.dumps(data).encode(),headers={'Content-Type':'application/json','X-Ingest-Key':KEY},method='POST')
    with urllib.request.urlopen(req,timeout=12) as response: return response.read().decode()

def main():
    if SIMULATE_GPS and (not SIMULATE or urlsplit(API_BASE).hostname not in ('localhost','127.0.0.1','::1')):
        raise RuntimeError('GPS simulation requires SIMULATE=1 and a local API')
    if SIMULATE_GPS:
        lat=float(os.getenv('SIM_GPS_LAT','4.6350'))
        lon=float(os.getenv('SIM_GPS_LON','-74.0650'))
        if not (-90<=lat<=90 and -180<=lon<=180): raise ValueError('Invalid simulated GPS coordinates')
    print('SkyNode starting; simulation:',SIMULATE,'station:',STATION,flush=True)
    while True:
        now=datetime.now(timezone.utc).isoformat()
        try:
            temp,hum,pressure=read_sensors()
            if any(v is None for v in (temp,hum,pressure)): raise ValueError('Incomplete sensor reading')
            payload={'schema_version':'1.0','message_id':str(uuid.uuid4()),'station_id':STATION,'timestamp_utc':now,'temperature_c':float(temp),'humidity_pct':float(hum),'pressure_hpa':float(pressure),'wind_speed_ms':None,'wind_direction_deg':None,'density_altitude_ft':None,'quality_flag':'SUSPECT' if SIMULATE else 'VALID'}
            if SIMULATE_GPS:
                payload.update(latitude=lat,longitude=lon,gps_fix=True)
            print(post('/ingest/telemetry',payload),payload,flush=True)
        except Exception as e: print('Reading or transmission failed:',repr(e),flush=True)
        time.sleep(INTERVAL)
if __name__=='__main__': main()
