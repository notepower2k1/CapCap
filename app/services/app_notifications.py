"""Notification identities and read state; contains no GUI or network calls."""
import hashlib
import json
import re


def clean_notifications(values):
    if not isinstance(values,list):return []
    items=[]
    for value in values[:20]:
        if not isinstance(value,dict):continue
        identifier=value.get('id','');kind=value.get('kind')
        if not isinstance(identifier,str) or not re.fullmatch(r'(?:notice|support):[a-f0-9-]{36}',identifier):continue
        if kind not in ('announcement','support'):continue
        title,content,date=(value.get(k,'') for k in ('title','content','created_at'))
        if not isinstance(title,str) or len(title)>160 or not isinstance(content,str) or len(content)>5000 or not isinstance(date,str) or len(date)>40:continue
        status=value.get('status','')
        if kind=='support' and status not in ('reviewing','resolved'):continue
        items.append({'id':identifier,'kind':kind,'title':title,'content':content,'created_at':date,'status':status,
                      'version':str(value.get('version',''))[:40],'revision':str(value.get('revision',''))[:20]})
    return items


def notification_items(status):
    if not status.get('verified') or not status.get('active') or 'updates' not in status.get('entitlements',[]):return []
    items=list(status.get('notifications',[])) if status.get('notifications_checked') else []
    update=status.get('update')
    if update and status.get('updates_checked'):
        items.append({'id':'release:'+update['version']+':'+update['channel'],'kind':'release','title':'','content':update.get('notes',''),
                      'version':update['version'],'channel':update['channel'],'url':update.get('url',''),'created_at':update.get('created_at','')})
    reads=status.get('notification_reads') or {}
    result=[];seen=set()
    for item in items:
        if item['id'] in seen:continue
        seen.add(item['id'])
        fingerprint=hashlib.sha256(json.dumps(item,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()
        result.append(item|{'fingerprint':fingerprint,'unread':reads.get(item['id'])!=fingerprint})
    return sorted(result,key=lambda item:item.get('created_at',''),reverse=True)
