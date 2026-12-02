"""CloudGuard AI host telemetry agent. Run inside the environment being monitored."""
import logging, os, platform, socket, time
import httpx
import psutil
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
URL=os.environ["CLOUDGUARD_URL"].rstrip("/")
TOKEN=os.environ["CLOUDGUARD_TOKEN"]
INTERVAL=max(5,int(os.getenv("CLOUDGUARD_INTERVAL","30")))
DISK_PATH=os.getenv("CLOUDGUARD_DISK_PATH", os.path.abspath(os.sep))

def collect():
    cpu=psutil.cpu_percent(interval=1); vm=psutil.virtual_memory()
    try: disk=float(psutil.disk_usage(DISK_PATH).percent)
    except (OSError, ValueError): disk=None
    try: io=psutil.disk_io_counters(); disk_read=float(io.read_bytes); disk_write=float(io.write_bytes)
    except Exception: disk_read=disk_write=None
    try: net=psutil.net_io_counters(); network_in=float(net.bytes_recv); network_out=float(net.bytes_sent)
    except Exception: net=None; network_in=network_out=None
    return cpu,float(vm.percent),disk,disk_read,disk_write,network_in,network_out

def main():
    previous=None; previous_at=time.monotonic(); running=True
    def stop(*_):
        nonlocal running; running=False
    try:
        import signal; signal.signal(signal.SIGINT,stop); signal.signal(signal.SIGTERM,stop)
    except Exception: pass
    with httpx.Client(timeout=10) as client:
        while running:
            try:
                cpu,memory,disk,read_total,write_total,recv_total,sent_total=collect(); now=time.monotonic(); elapsed=max(now-previous_at,1)
                if previous:
                    _,_,_,old_read,old_write,old_recv,old_sent=previous
                    disk_read=max(0,read_total-old_read)/elapsed if read_total is not None and old_read is not None else None
                    disk_write=max(0,write_total-old_write)/elapsed if write_total is not None and old_write is not None else None
                    network_in=max(0,recv_total-old_recv)/elapsed if recv_total is not None and old_recv is not None else None
                    network_out=max(0,sent_total-old_sent)/elapsed if sent_total is not None and old_sent is not None else None
                else: disk_read=disk_write=network_in=network_out=None
                payload={"cpu":cpu,"memory":memory,"disk":disk,"network_in":network_in,"network_out":network_out,"disk_read":disk_read,"disk_write":disk_write,"uptime":psutil.boot_time() and max(0,time.time()-psutil.boot_time()),"host_info":f"hostname={socket.gethostname()} platform={platform.platform()}","requests_per_min":None,"exceptions":None,"logs":f"host={socket.gethostname()} platform={os.name}"}
                response=client.post(URL+"/agent/telemetry",json=payload,headers={"Authorization":"Bearer "+TOKEN}); response.raise_for_status(); logging.info("Telemetry sent")
                previous=(cpu,memory,disk,read_total,write_total,recv_total,sent_total); previous_at=now
            except Exception: logging.exception("Telemetry submission failed")
            for _ in range(INTERVAL):
                if not running: break
                time.sleep(1)
if __name__ == "__main__": main()
