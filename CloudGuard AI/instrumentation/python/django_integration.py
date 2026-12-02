"""Add this middleware to Django settings and install the OpenTelemetry Django instrumentor."""
import os,time,threading,requests
from django.core.exceptions import MiddlewareNotUsed
from opentelemetry.instrumentation.django import DjangoInstrumentor
DjangoInstrumentor().instrument()
class CloudGuardMetricsMiddleware:
    requests=0; exceptions=0
    def __init__(self,get_response): self.get_response=get_response; self.last=time.monotonic(); threading.Thread(target=self.export,daemon=True).start()
    def __call__(self,request):
        type(self).requests+=1
        try: return self.get_response(request)
        except Exception: type(self).exceptions+=1; raise
    def export(self):
        while True:
            time.sleep(30); req=type(self).requests*2; exc=type(self).exceptions; type(self).requests=type(self).exceptions=0
            try: requests.post(os.environ['CLOUDGUARD_URL'].rstrip('/')+'/application/telemetry',json={'requests_per_min':req,'exceptions':exc,'runtime':'python','framework':'django'},headers={'Authorization':'Bearer '+os.environ['CLOUDGUARD_INSTRUMENTATION_TOKEN']},timeout=10)
            except requests.RequestException: pass
