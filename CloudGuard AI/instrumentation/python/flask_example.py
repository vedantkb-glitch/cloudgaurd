import os,time,threading,requests
from flask import Flask
from opentelemetry.instrumentation.flask import FlaskInstrumentor
app=Flask(__name__); FlaskInstrumentor().instrument_app(app)
url=os.environ['CLOUDGUARD_URL'].rstrip('/'); token=os.environ['CLOUDGUARD_INSTRUMENTATION_TOKEN']; lock=threading.Lock(); count=errors=0; started=time.time()
@app.before_request
def before():
    global count; count+=1
@app.errorhandler(Exception)
def error(exc):
    global errors; errors+=1; return 'internal error',500
@app.get('/')
def root(): return {'ok':True}
def export():
    global count,errors
    while True:
        time.sleep(30)
        with lock: req=count*2; exc=errors; count=errors=0
        try: requests.post(url+'/application/telemetry',json={'requests_per_min':req,'exceptions':exc,'runtime':'python','framework':'flask'},headers={'Authorization':'Bearer '+token},timeout=10)
        except requests.RequestException: pass
if __name__=='__main__': threading.Thread(target=export,daemon=True).start(); app.run()
