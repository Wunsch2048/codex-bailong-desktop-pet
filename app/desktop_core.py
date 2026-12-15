"""Desktop configuration, action arbitration and bounded physics (no Qt)."""
import copy
import json
import logging
import math
import os
import sys
import time
from pathlib import Path

from version import VERSION
PET_SCALE_LIMITS=(.4,2.5)
CARD_SCALE_LIMITS=(1.,1.25)
WINDOW_LAYERS=('top','normal','bottom')
DEFAULTS=dict(schema=2,ui_animation_mode='quality',theme='bailong',theme_accent='#8b78a6',theme_surface='#fcfafc',theme_ink='#393343',scale=1.0,playback_speed=1.0,action_gap=2.0,
    random_interval=25.0,move_speed=55.0,move_range=1.0,wander_range_revision=1,wander_horizontal_only=True,wander_home=None,wander_mode='edge',wander_side='auto',wander_zone=[.50,.18,.99,.99],drag_physics=True,edge_docking=True,
    on_top=True,window_layer='top',codex_focus_only=False,card_scale=1.0,link_surface_scale=False,
    video_fullscreen_yield=True,fullscreen_yield_mode='video',no_move=False,mouse_through=False,wandering=True,random_actions=True,
    commentary=True,sound=True,bubble=True,quota_visible=True,quota_decline_threshold=10.,quota_increase_threshold=15.,self_talk=False,character_visible=True,card_anchor=None,panel_detached=False,codex_exit=False,
    status_actions=True,status_action_interval=12.,status_response_revision=2,update_checks=True,token_chart_range='all',bubble_mode='auto',
    capsule_action='chatgpt',capsule_website='',talk_min=30.0,talk_max=90.0,talk_quiet=True,
    talk_lines=['忙完记得休息一下。','我在这里陪着你。','今天也一起把小事做好吧。'],
    facing=1,character='builtin',character_preferences={},chat_follow=False)

def atomic_json(path,value):
    import uuid
    path=Path(path)
    suffix='.'+uuid.uuid4().hex+'.tmp'
    if os.name=='nt':
        absolute=os.path.abspath(path)
        # The adjacent UUID temporary name is longer than the final file.
        # Use an extended path only when either write can encounter MAX_PATH.
        units=len(absolute.encode('utf-16-le','surrogatepass'))//2
        if units+len(suffix)>=260 and not absolute.startswith(('\\\\?\\','\\\\.\\')):
            prefix='\\\\?\\UNC\\' if absolute.startswith('\\\\') else '\\\\?\\'
            path=Path(prefix+(absolute[2:] if absolute.startswith('\\\\') else absolute))
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+suffix)
    try:
        temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
        for attempt in range(3):
            try:os.replace(temp,path);break
            except PermissionError:
                if attempt==2:raise
                time.sleep(.005*(attempt+1))
    finally:
        try:temp.unlink(missing_ok=True)
        except OSError:logging.getLogger(__name__).warning('JSON 临时文件清理失败',exc_info=True)

def normalized(raw):
    out=copy.deepcopy(DEFAULTS);out.update(raw if isinstance(raw,dict) else {})
    if out.get('ui_animation_mode') not in ('performance','quality'):out['ui_animation_mode']='quality'
    from theme_registry import theme_id,valid_hex
    out['theme']=theme_id(out.get('theme'))
    for key in ('theme_accent','theme_surface','theme_ink'):
        if not valid_hex(out.get(key)):out[key]=DEFAULTS[key]
    if out['theme']=='custom':
        from theme_registry import values
        try:values('custom',out)
        except ValueError:out['theme']='bailong'
    # A saved value equal to an older default may still be a deliberate choice.
    # New defaults apply to absent keys, never overwrite valid saved tuning.
    out['wander_range_revision']=1
    from roaming import MODES,clean_zone
    if out.get('wander_mode') not in MODES:out['wander_mode']='edge'
    if out.get('wander_side') not in ('auto','left','right'):out['wander_side']='auto'
    out['wander_zone']=clean_zone(out.get('wander_zone'))
    out['status_response_revision']=2
    for k,lo,hi in [('scale',*PET_SCALE_LIMITS),('card_scale',*CARD_SCALE_LIMITS),('playback_speed',.25,3),('action_gap',0,60),
        ('random_interval',3,600),('move_speed',10,300),('move_range',.1,1),
        ('talk_min',5,3600),('talk_max',5,7200),('status_action_interval',8,120),
        ('quota_decline_threshold',1,100),('quota_increase_threshold',1,100)]:
        try:v=float(out[k]);out[k]=min(hi,max(lo,v)) if math.isfinite(v) else DEFAULTS[k]
        except (TypeError,ValueError):out[k]=DEFAULTS[k]
    for k,v in DEFAULTS.items():
        if isinstance(v,bool):out[k]=out[k] if isinstance(out[k],bool) else v
    if not isinstance(raw,dict) or raw.get('window_layer') not in WINDOW_LAYERS:
        out['window_layer']='top' if out['on_top'] else 'normal'
    out['on_top']=out['window_layer']=='top'
    home=out.get('wander_home')
    try:
        if not isinstance(home,dict) or not isinstance(home.get('screen'),str):raise ValueError
        rx,ry=float(home['rx']),float(home['ry'])
        if not math.isfinite(rx) or not math.isfinite(ry):raise ValueError
        out['wander_home']=dict(screen=home['screen'][:128],rx=max(0,min(1,rx)),ry=max(0,min(1,ry)))
    except (KeyError,TypeError,ValueError):out['wander_home']=None
    out['talk_max']=max(out['talk_min'],out['talk_max'])
    out['talk_lines']=[str(s)[:500] for s in out['talk_lines'][:200]] if isinstance(out['talk_lines'],list) else DEFAULTS['talk_lines'][:]
    out['facing']=-1 if out['facing']==-1 else 1
    if out['token_chart_range'] not in ('all','30d','7d','day'):out['token_chart_range']='all'
    if isinstance(raw,dict) and 'fullscreen_yield_mode' not in raw:
        out['fullscreen_yield_mode']='video' if raw.get('video_fullscreen_yield',True) else 'off'
    if out.get('fullscreen_yield_mode')=='all':out['fullscreen_yield_mode']='game_video'
    if out.get('fullscreen_yield_mode') not in ('off','video','game_video'):
        out['fullscreen_yield_mode']='video' if out.get('video_fullscreen_yield',True) else 'off'
    if sys.platform=='darwin' and out['fullscreen_yield_mode']!='off':out['fullscreen_yield_mode']='game_video'
    # Keep the pre-mode key as a compatibility mirror for older diagnostics.
    out['video_fullscreen_yield']=out['fullscreen_yield_mode']=='video'
    if out['bubble_mode'] not in ('auto','mini','minimal'):out['bubble_mode']='auto'
    from quick_actions import action_info
    out['capsule_action']=action_info(out['capsule_action'])[0]
    out['capsule_website']=str(out['capsule_website'] or '')[:2048]
    if out['capsule_action']=='website':
        from quick_actions import website_url
        try:out['capsule_website']=website_url(out['capsule_website'])
        except ValueError:out['capsule_action']='chatgpt'
    if not isinstance(out['character_preferences'],dict):out['character_preferences']={}
    out['schema']=2
    return out

def settings_from_backup(raw,current):
    """Accept desktop snapshots and older partial settings, never arbitrary JSON."""
    def invalid():
        raise ValueError('请选择有效的白龙桌宠设置备份。')
    def number(value):
        return type(value) in (int,float) and math.isfinite(value)
    def check_field(key,value):
        default=DEFAULTS[key]
        if isinstance(default,bool) and not isinstance(value,bool):invalid()
        if type(default) in (int,float) and not number(value):invalid()
        if isinstance(default,str) and not isinstance(value,str):invalid()
        if key=='talk_lines' and (not isinstance(value,list) or not all(isinstance(s,str) for s in value)):invalid()
        if key=='wander_zone' and (not isinstance(value,list) or len(value)!=4 or not all(map(number,value))):invalid()
    if not isinstance(raw,dict) or not (
            {'bubble_mode','capsule_action','wander_mode','character_visible','quota_visible'} & raw.keys()
            or {'wandering','random_actions'} <= raw.keys()):invalid()
    if 'schema' in raw and raw['schema'] not in (1,2):invalid()
    if {'providers','system_prompt','messages','access_token','refresh_token'} & raw.keys():invalid()
    fields={k:v for k,v in raw.items() if k in DEFAULTS or k in ('screen_position','position')}
    for key in fields.keys() & DEFAULTS.keys():check_field(key,fields[key])
    if 'position' in fields:
        pos=fields['position']
        if not isinstance(pos,list) or len(pos)!=2 or not all(number(v) and -(2**31)<=round(v)<2**31 for v in pos):invalid()
    for key,axis in (('screen_position','ry'),('wander_home','ry'),('card_anchor','bottom')):
        data=fields.get(key)
        if data is None and key!='screen_position':continue
        if key not in fields:continue
        if not isinstance(data,dict) or not isinstance(data.get('screen'),str):invalid()
        if not number(data.get('rx')) or not number(data.get(axis)):invalid()
        fields[key]={k:data[k] for k in ('screen','rx',axis)}
    preferences=fields.get('character_preferences',{})
    if not isinstance(preferences,dict):invalid()
    for prefs in preferences.values():
        if not isinstance(prefs,dict) or prefs.keys()-{'scale','playback_speed','talk_lines'}:invalid()
        for key,value in prefs.items():check_field(key,value)
    if 'character' in fields and not fields['character']:invalid()
    # Inherit missing preferences, while respecting pre-layer and pre-mode backups.
    merged=dict(current,**fields)
    if 'position' in fields and 'screen_position' not in fields:merged['screen_position']=None
    if 'on_top' in fields and 'window_layer' not in fields:merged.pop('window_layer',None)
    if 'video_fullscreen_yield' in fields and 'fullscreen_yield_mode' not in fields:merged.pop('fullscreen_yield_mode',None)
    result=normalized(merged)
    for key in ('theme','bubble_mode','capsule_action','window_layer','wander_mode','token_chart_range'):
        if key in fields and result[key]!=fields[key]:invalid()
    return result


def surface_settings(current,changes):
    """Scale by the same relative step, preserving any pre-existing ratio."""
    changes=dict(changes)
    if 'on_top' in changes and 'window_layer' not in changes:
        changes['window_layer']='top' if changes['on_top'] else 'normal'
    result=normalized(dict(current,**changes))
    sized=[key for key in ('scale','card_scale') if key in changes]
    if result['link_surface_scale'] and len(sized)==1:
        keys=('scale','card_scale')
        old={key:current.get(key,1.) for key in keys}
        key=sized[0];ratio=result[key]/old[key]
        minimum=max(PET_SCALE_LIMITS[0]/old['scale'],CARD_SCALE_LIMITS[0]/old['card_scale'])
        maximum=min(PET_SCALE_LIMITS[1]/old['scale'],CARD_SCALE_LIMITS[1]/old['card_scale'])
        ratio=min(maximum,max(minimum,ratio))
        for key in keys:result[key]=round(old[key]*ratio,6)
    return result

PRIORITY={'idle':0,'turn':1,'walk':1,'variant':2,'reaction':2,'click':5,'quota':5,'task':7,'landing':8,'throw':9,'drag':10}
class ActionGate:
    def __init__(self):self.state='idle';self.pending=None
    def request(self,state,item=None,force=False):
        if force or PRIORITY.get(state,2)>=PRIORITY.get(self.state,2):
            self.state=state;return True
        if state=='task':self.pending=(state,item)
        return False
    def finish(self):
        pending=self.pending;self.pending=None;self.state='idle';return pending

def physics_step(x,y,vx,vy,dt,bounds):
    dt=min(.05,max(0,dt));left,top,right,bottom=bounds
    x+=vx*dt;y+=vy*dt
    if x<left:x=left;vx=abs(vx)*.45
    if x>right:x=right;vx=-abs(vx)*.45
    if y<top:y=top;vy=abs(vy)*.45
    if y>bottom:y=bottom;vy=-abs(vy)*.45
    drag=math.exp(-3.8*dt);vx*=drag;vy*=drag
    return x,y,vx,vy,math.hypot(vx,vy)<15

def relative_position(x,y,w,h,area,name):
    left,top,aw,ah=area
    return dict(screen=name,rx=max(0,min(1,(x-left)/max(1,aw-w))),ry=max(0,min(1,(y-top)/max(1,ah-h))))

def restore_position(saved,w,h,area):
    left,top,aw,ah=area
    return round(left+max(0,aw-w)*max(0,min(1,float(saved.get('rx',.85))))),round(top+max(0,ah-h)*max(0,min(1,float(saved.get('ry',.85)))))


def local_roam_bounds(home,size,area,amount,horizontal_only):
    """Use the screen width for full horizontal roam, or a local free corridor."""
    left,top,width,height=area;pet_width,pet_height=size
    minimum_x=left+8;maximum_x=max(minimum_x,left+width-pet_width-8)
    minimum_y=top+8;maximum_y=max(minimum_y,top+height-pet_height-8)
    anchor_x=min(maximum_x,max(minimum_x,home[0]))
    anchor_y=min(maximum_y,max(minimum_y,home[1]))
    if horizontal_only:
        span=(maximum_x-minimum_x)*max(.1,min(1,amount))
        start=max(minimum_x,min(anchor_x-span/2,maximum_x-span))
        return (start,anchor_y,start+span,anchor_y)
    reach_x=max(24,width*.22*amount)
    reach_y=max(16,height*.10*amount)
    return (max(minimum_x,anchor_x-reach_x),max(minimum_y,anchor_y-reach_y),
            min(maximum_x,anchor_x+reach_x),min(maximum_y,anchor_y+reach_y))


def local_roam_target(position,bounds,speed,horizontal_only,uniform,amount=.75):
    """Stop horizontal strolls at corridor edges; keep free movement local."""
    x,y=position;left,top,right,bottom=bounds
    if horizontal_only:
        width=right-left
        if width<48:return None
        edge=min(140,max(36,width*.12))
        if x<=left+edge:side='right' if uniform(0,1)<.35 else 'left'
        elif x>=right-edge:side='left' if uniform(0,1)<.35 else 'right'
        else:side='left' if x-left<right-x else 'right'
        zone=(left,min(right,left+edge)) if side=='left' else (max(left,right-edge),right)
        tx=uniform(*zone)
        if abs(tx-x)<24:
            tx=max(zone,key=lambda candidate:abs(candidate-x))
            if abs(tx-x)<24:tx=right if side=='left' else left
        return (tx,y) if abs(tx-x)>=24 else None
    travel=max(48,speed*(1+4*max(.1,min(1,amount))))
    start_x,end_x=max(left,x-travel),min(right,x+travel)
    if start_x>end_x:start_x=end_x=left if x<left else right
    tx=uniform(start_x,end_x)
    if abs(tx-x)<24:tx=start_x if abs(start_x-x)>abs(end_x-x) else end_x
    start_y,end_y=max(top,y-travel*.5),min(bottom,y+travel*.5)
    if start_y>end_y:start_y=end_y=top if y<top else bottom
    ty=uniform(start_y,end_y)
    return (tx,ty) if math.hypot(tx-x,ty-y)>=24 else None
