"""Reproducible native queue, local RPC, retry and history performance. macOS only."""
import argparse
import json
import math
import os
import platform
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from desktop_native import native_flags
from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parents[1]


def fixture(file):
    # A fixed 2x desktop dashboard. No screenshots, private files, or remote data.
    im=Image.new("RGB",(2880,1800),"#f6f8fc")
    d=ImageDraw.Draw(im)
    d.rectangle((0,0,450,1800),fill="#15243c")
    d.text((45,48),"Projects",fill="white",font_size=48)
    for n in range(15):
        d.text((55,170+n*86),f"Workspace / {n:02}",fill="#bdc9de",font_size=29)
    for card in range(12):
        x=500+card%3*780
        y=64+card//3*433
        d.rounded_rectangle((x,y,x+730,y+379),24,fill="white",outline="#d0daea",width=2)
        d.text((x+37,y+30),f"Review #{card+1:02}",fill="#182946",font_size=37)
        d.text((x+38,y+92),"Selections, versions and visual feedback",fill="#8291af",font_size=27)
        for n in range(42):
            height=int(150+42*math.sin(n/4+card)-60*math.cos(n/2))
            d.rounded_rectangle((x+40+n*15,y+330-height*.72,x+49+n*15,y+330),4,fill="#3579eb")
    im.save(file)


def trial(tool,image,n,mode):
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=str(sock.getsockname()[1])
        sock.close()
        env={**os.environ,"AGENTREVIEW_HOME":tmp,"AGENTREVIEW_CONFIG_HOME":tmp,
            "AGENTREVIEW_PORT":port,"AR_BENCH":"1","AR_MODE":mode,"AR_PYTHON":sys.executable}
        env.pop("T3CODE_THREAD_ID",None)
        if mode=="original":
            (Path(tmp)/"prefs.json").write_text(json.dumps({"vision_mode":"original"}))
        service=subprocess.Popen([sys.executable,"-m","agentreview.cli","serve"],env=env,cwd=ROOT,
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            with httpx.Client(timeout=1,trust_env=False) as connection:
                for _ in range(100):
                    try:
                        if connection.get(f"http://127.0.0.1:{port}/api/health").json().get("rpc"): break
                    except httpx.TransportError:
                        time.sleep(0.05)
                else: raise RuntimeError("local test service failed to start")
            return json.loads(subprocess.check_output([tool,str(n),image],cwd=ROOT,env=env,timeout=180))
        finally:
            service.terminate()
            service.wait(timeout=10)


def stats(rows):
    result={}
    for key in rows[0]:
        samples=[]
        for row in rows:
            v=row[key]
            samples.extend(v if isinstance(v,list) else [v])
        if key.endswith("_ms"):
            result[key]={"median":round(statistics.median(samples),2),
                "p95":round(sorted(samples)[math.ceil(len(samples)*.95)-1],2),"n":len(samples)}
        elif key.endswith("_rss"):
            result[key+"_mib"]=round(max(samples)/1048576,2)
        else:
            result[key]=int(statistics.median(samples))
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs",type=int,default=3)
    parser.add_argument("--mode",choices=["balanced","original"],default="balanced")
    parser.add_argument("--sizes",type=int,nargs="+",default=[1,10,50])
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    if sys.platform!="darwin" or args.runs<1 or min(args.sizes)<1 or max(args.sizes)>100:
        parser.error("Use macOS and 1–100 items per batch")
    with tempfile.TemporaryDirectory() as folder:
        image=Path(folder)/"synthetic.png"
        fixture(image)
        tool=Path(folder)/"queue"
        subprocess.run([*native_flags(),"tests/queue_benchmark.m","-o",tool],check=True,cwd=ROOT)
        rows=[]
        for n in args.sizes:
            runs=[trial(tool,image,n,args.mode) for _ in range(args.runs)]
            rows.append(stats(runs))
            print(json.dumps(rows[-1]),flush=True)
        if args.output:
            args.output.write_text(json.dumps({"mode":args.mode,"runs":args.runs,
                       "os":platform.mac_ver()[0],"machine":platform.machine(),"results":rows},indent=2)+"\n")


if __name__=="__main__":
    main()
