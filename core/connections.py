"""Device readiness before classroom admission; live polling, not an SSID guess."""
import json
import os
from pathlib import Path
import re
import time
import threading

from core.device_hub import parse_devices


def configuration(root):
    root=Path(root)
    try:
        data=json.loads((root/'device-connections.json').read_text(encoding='utf-8'))
        if isinstance(data,dict) and isinstance(data.get('devices'),dict):return data
    except (OSError,ValueError):pass
    mapping=parse_devices(os.getenv('EDULINK_DEVICES',''))
    port=int(os.getenv('EDULINK_ESP_PORT','8080'))
    # Reuse only network-device settings from an explicitly configured source
    # workspace. Do not import its keys, student database or face images.
    if not mapping:
        from core.camera_runtime import runtime_config
        source=runtime_config(root).get('source_root')
        if source:
            from dotenv import dotenv_values
            values=dotenv_values(Path(source)/'.env')
            mapping=parse_devices(values.get('EDULINK_DEVICES') or '')
            port=int(values.get('EDULINK_ESP_PORT') or port)
    return {'devices':mapping,'port':port}


def device_mapping(root,store):
    mapping=dict(configuration(root)['devices'])
    for profile in store._q("SELECT device_id,legacy_name FROM student_profiles WHERE enrollment_status='active'"):
        if profile['device_id']:mapping[profile['device_id']]=profile['legacy_name']
    return mapping


class ConnectionGate:
    def __init__(self,classroom,required=False):
        self.classroom=classroom
        self.hardware=classroom.hardware
        self.required=required
        self.admitted=not required
        self.error=''
        self.stop_event=threading.Event()
        self.thread=None

    def start_monitor(self):
        self.thread=threading.Thread(target=self._monitor,daemon=True,name='device-connections')
        self.thread.start()

    def check_connection(self):
        if self.required and not self.ready():
            self.classroom.pause_for_connection()

    def _monitor(self):
        while not self.stop_event.wait(.5):
            try:self.check_connection()
            except Exception as exc:self.error=str(exc)[:400]

    def close(self):
        self.stop_event.set()
        if self.thread:self.thread.join(timeout=5)

    def start(self):
        try:
            self.hardware.action('devices_start')
            self.error=''
        except Exception as exc:
            self.error=str(exc)[:400]

    def ready(self):
        mapping=device_mapping(self.hardware.root,self.classroom.store)
        hub=self.hardware.hub
        if hub:
            with hub.lock:
                for dev,name in mapping.items():
                    if dev not in hub.devices:hub.devices[dev]={'name':name,'last':0.0,'queue':[]}
                    else:hub.devices[dev]['name']=name
        required=self.required_mapping(mapping)
        ready=bool(required) and hub is not None and all(hub.connected(dev) for dev in required)
        if not ready and self.required:self.admitted=False
        return ready

    def required_mapping(self,known=None):
        known=known if known is not None else device_mapping(self.hardware.root,self.classroom.store)
        configured=configuration(self.hardware.root)['devices']
        return {dev:known.get(dev,label) for dev,label in configured.items()} if configured else known

    def snapshot(self):
        ready=self.ready()
        mapping=self.required_mapping()
        hub=self.hardware.hub
        devices=[]
        for dev,name in mapping.items():
            last=hub.devices.get(dev,{}).get('last',0) if hub else 0
            devices.append({'id':dev,'name':name,'online':bool(hub and hub.connected(dev)),
                            'last_seen_seconds':round(max(0,time.time()-last),1) if last else None})
        from core.esp_link import local_ip
        address=next((hub.devices[d['id']].get('server_ip') for d in devices
                      if d['online'] and hub.devices[d['id']].get('server_ip')),None) if hub else None
        address=address or local_ip()
        server_port=hub.server.server_port if hub and hub.server else configuration(self.hardware.root)['port']
        return {'required':self.required,'ready':ready,'admitted':self.admitted,
                'devices':devices,'total':len(devices),'connected':sum(d['online'] for d in devices),
                'hub_running':hub is not None,'server_url':f'http://{address}:{server_port}' if hub else '',
                'network_ready':address!='127.0.0.1' or bool(any(d['online'] for d in devices)),
                'port':configuration(self.hardware.root)['port'],'error':self.error}

    def enter(self):
        if not self.ready():raise ValueError('Connect every required student device before entering the classroom')
        self.admitted=True
        return self.snapshot()

    def allowed(self):
        return not self.required or (self.ready() and self.admitted)

    def configure(self,data):
        if self.classroom._active():raise ValueError('Pause or end the class before changing device connections')
        devices=data.get('devices');port=data.get('port',8080)
        if not isinstance(devices,dict) or not 1<=len(devices)<=200:
            raise ValueError('Add 1–200 required device IDs')
        if type(port) is not int or not 1024<=port<=65535:
            raise ValueError('Use a device port between 1024 and 65535')
        for dev,name in devices.items():
            if not isinstance(dev,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',dev):
                raise ValueError('Device IDs must use letters, numbers, underscores or hyphens')
            if not isinstance(name,str) or not name.strip() or len(name)>100:
                raise ValueError('Give each device a short label')
        payload={'devices':{d:n.strip() for d,n in devices.items()},'port':port}
        root=self.hardware.root;root.mkdir(parents=True,exist_ok=True)
        tmp=root/'device-connections.tmp';tmp.write_text(json.dumps(payload,indent=2),encoding='utf-8')
        tmp.replace(root/'device-connections.json')
        self.admitted=False if self.required else True
        self.hardware.action('devices_stop')
        self.start()
        return self.snapshot()
