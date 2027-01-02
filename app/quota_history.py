"""Persistent quota observations and conservative cross-cycle comparisons.

Only counters, timestamps and plan labels are retained. Import is incremental
and bounded; no account credentials or conversation text are stored.
"""
import json
import math
import time
from datetime import datetime
from statistics import median,quantiles

WEEK=604800


def migrate(db):
    from quota_ledger import migrate_accounts
    db.execute('''CREATE TABLE IF NOT EXISTS quota_observations (
        stamp REAL NOT NULL, deadline REAL NOT NULL, remaining REAL NOT NULL,
        source TEXT NOT NULL, plan TEXT NOT NULL DEFAULT '', boundary REAL,
        reset_kind TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(stamp,deadline,remaining))''')
    db.execute('CREATE INDEX IF NOT EXISTS quota_observation_time ON quota_observations(stamp)')
    db.execute('CREATE TABLE IF NOT EXISTS quota_history_files (path TEXT PRIMARY KEY, offset INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS quota_cycle_snapshots (id TEXT PRIMARY KEY, record TEXT NOT NULL)')
    migrate_accounts(db)


def valid_sample(stamp,deadline,remaining):
    return (all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)
                for v in (stamp,deadline,remaining)) and stamp>0 and
            stamp<deadline<=stamp+WEEK+300 and 0<=remaining<=100)


def store(db,stamp,deadline,remaining,source='log',plan='',boundary=None,reset_kind=''):
    if not valid_sample(stamp,deadline,remaining):return False
    if boundary is not None and not (isinstance(boundary,(int,float)) and
            math.isfinite(boundary) and deadline-WEEK-300<=boundary<=stamp):boundary=None
    db.execute('''INSERT INTO quota_observations VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(stamp,deadline,remaining) DO UPDATE SET
        source=CASE WHEN excluded.source='live' THEN 'live' ELSE source END,
        plan=CASE WHEN source='live' AND excluded.source!='live' AND plan!='' THEN plan
                  WHEN excluded.plan!='' THEN excluded.plan ELSE plan END,
        boundary=COALESCE(excluded.boundary,boundary),
        reset_kind=CASE WHEN excluded.reset_kind!='' THEN excluded.reset_kind ELSE reset_kind END''',
        (stamp,deadline,remaining,source,str(plan or '').lower()[:40],boundary,reset_kind))
    return True


def record_line(db,line):
    if b'"rate_limits"' not in line or b'token_count' not in line:return
    try:
        obj=json.loads(line);p=obj.get('payload') or {}
        if obj.get('type')!='event_msg' or p.get('type')!='token_count':return
        info=p.get('info') or {};limits=p.get('rate_limits') or info.get('rate_limits')
        if not isinstance(limits,dict) or limits.get('limit_id') not in (None,'codex'):return
        from enhanced_core import windows_from_limits
        from token_analytics import stamp_of
        stamp=stamp_of(obj)
        windows=windows_from_limits(limits)
        for w in windows:
            if w['name']=='一周' and store(db,stamp,w.get('resetsAt'),w['remaining'],plan=w.get('plan')):
                from quota_ledger import link_event
                link_event(db,obj,stamp,w,info,windows)
    except (ValueError,TypeError,AttributeError):return


def import_step(db,files,stop=lambda:False,seconds=.3,max_bytes=64*1024*1024):
    """Resume at per-file byte offsets, including complete zero-usage events."""
    deadline=time.monotonic()+seconds;read=0;pending=False;errors=0
    offsets=dict(db.execute('SELECT path,offset FROM quota_history_files'))
    for path in sorted(files,reverse=True):
        key=str(path.resolve())
        try:size=path.stat().st_size
        except OSError:errors+=1;continue
        offset=offsets.get(key,0)
        if size<offset:offset=0
        if size==offset:continue
        if stop() or time.monotonic()>=deadline or read>=max_bytes:
            pending=True;continue
        try:
            with path.open('rb') as stream:
                stream.seek(offset)
                while not stop() and time.monotonic()<deadline and read<max_bytes:
                    line=stream.readline(4*1024*1024);read+=len(line)
                    if not line:break
                    if not line.endswith(b'\n'):
                        if len(line)<4*1024*1024:break
                        while line and not line.endswith(b'\n') and not stop():
                            line=stream.readline(4*1024*1024);read+=len(line)
                        if not line.endswith(b'\n'):break
                        offset=stream.tell();continue
                    offset=stream.tell();record_line(db,line)
            db.execute('INSERT OR REPLACE INTO quota_history_files VALUES(?,?)',(key,offset))
            if offset<size:pending=True
        except OSError:errors+=1
    return dict(pending=pending,errors=errors,bytes_read=read)


def capacity_doubled(previous,remaining,plan):
    """A rounded Pro denominator change, not proof of an official promotion.

    Require a material rise away from a full refill. Confirmation and unchanged
    deadline are handled by partition; never apply this to a plan change.
    """
    return bool(str(plan or '').lower() in ('pro','prolite','proheavy') and
        remaining-previous>=10 and previous<=80 and remaining<95 and
        abs(2*(100-remaining)-(100-previous))<=3)


def partition(samples):
    """Confirm rises before they affect a cycle; concurrent logs can lag."""
    cycles=[];current=None;last=None;live_stamp=None;pending_plan=None
    for sample in samples:
        stamp,deadline,remaining,source,plan,boundary,kind=sample
        if not valid_sample(stamp,deadline,remaining):continue
        if last and stamp<=last[0]:continue
        change='';candidate=None
        if current:
            plan_change=bool(plan and current['plan'] and plan!=current['plan'])
            if plan_change and source!='live' and live_stamp is not None and stamp-live_stamp<=180:
                if not pending_plan or pending_plan[4]!=plan:pending_plan=sample
                continue
            # A live account switch may legitimately return to an earlier deadline.
            # A delayed rollout alone cannot override a different live plan.
            if deadline<current['deadline']-1800 and not (plan_change and source=='live'):continue
            candidate=current.pop('rise_candidate',None)
            if plan_change:
                change='changed'
                # Older clients persisted the previous account's refill as this
                # sample's boundary. Never move the switch before its evidence.
                # A delayed, conflicting log cannot displace the live plan.
                # When live confirmation follows, retain its first matching
                # log boundary so the intervening usage follows that plan.
                if (source=='live' and pending_plan and pending_plan[4]==plan
                        and last[0]<pending_plan[0]<stamp and stamp-pending_plan[0]<=180
                        and abs(pending_plan[1]-deadline)<=1800):
                    candidate=pending_plan
                    boundary=pending_plan[0]
                else:boundary=stamp
            elif (remaining==last[2]==100 and deadline>current['deadline']
                    and (current.get('rolling_full_deadline') or deadline>current['deadline']+1800)
                    and stamp<current['deadline']-120 and stamp-last[0]<=1800
                    and abs(deadline-stamp-WEEK)<=300 and abs(last[1]-last[0]-WEEK)<=300):
                # While full, the service can keep reporting a week from the
                # observation. Keep tracking it once the drift crosses a window boundary.
                current.update(deadline=deadline,rolling_full_deadline=True)
            elif deadline>current['deadline']+1800:
                if stamp>=current['deadline']-120:change='natural'
                elif remaining-last[2]>=10:change='extra'
                else:change='changed'  # A shifted window without a refill is not a proven bonus.
            elif (boundary and boundary>current['start']+300 and boundary>(last[0] if last else 0)
                    and remaining>last[2]+1
                    and not capacity_doubled(last[2],remaining,current['plan'])
                    and not (candidate and capacity_doubled(last[2],candidate[2],current['plan']))):
                # A stale local-reset file can report the first post-restart
                # observation as a refill. Within the same weekly deadline,
                # a boundary hint alone must not split an unchanged/falling
                # balance and discard the already observed quota coverage.
                change=kind or 'extra'
            elif (candidate and 0<stamp-candidate[0]<=1800 and
                    remaining>last[2]+1 and remaining>=candidate[2]-2):
                if capacity_doubled(last[2],candidate[2],current['plan']):
                    # Normalize the older denominator in memory only. Preserve
                    # the cycle identity, Token interval and raw stored samples.
                    current['samples']=[tuple([s[0],s[1],100-(100-s[2])/2,*s[3:]]) for s in current['samples']]
                    current['capacity_factor']=current.get('capacity_factor',1)*2
                    current['capacity_changes']=current.get('capacity_changes',[])+[candidate[0]]
                    current['samples'].append(candidate)
                elif candidate[2]-last[2]>=10:
                    change='extra';boundary=candidate[0]
                else:
                    # A sustained small rise makes the slope unreliable, but
                    # an isolated older snapshot must not poison the whole week.
                    current['corrected']=True
                    current['samples'].append(candidate)
            elif remaining>last[2]+1:
                current['rise_candidate']=sample
                continue
        if current is None or change:
            if current:
                if boundary is not None and not last[0]<boundary<=stamp:boundary=None
                current['end']=min(boundary or stamp,current['deadline']) if change=='natural' else (boundary or stamp)
                current['closed']=True
            start=(boundary if boundary else deadline-WEEK) if not current or change=='natural' else (boundary or stamp)
            start=min(stamp,max(deadline-WEEK,start))
            if current and change!='natural':start=current['end']
            if current and change=='natural':
                # A small deadline correction must not overlap the previous
                # week or open a gap. Leave truly unobserved weeks unfilled.
                if start<=current['end']+120:start=current['end']
            current=dict(id=f'{int(start)}:{int(deadline)}',start=start,deadline=deadline,
                kind=change or (kind if kind in ('natural','extra') else 'inferred'),plan=plan,
                samples=[],closed=False,end=None)
            cycles.append(current)
            if candidate and boundary==candidate[0]:current['samples'].append(candidate)
        pending_plan=None
        if plan:current['plan']=plan
        if source=='live':live_stamp=stamp
        current['samples'].append(sample);last=sample
    return cycles


def token_span(db,start,end,models=False,*,scoped=False):
    source='quota_filtered_usage' if scoped else 'usage'
    if models:
        return list(db.execute(f'''SELECT model,SUM(tokens),SUM(input_tokens),SUM(output_tokens),MIN(known)
            FROM {source} WHERE stamp>? AND stamp<=? GROUP BY model ORDER BY SUM(tokens) DESC''',(start,end)))
    return db.execute(f'SELECT COALESCE(SUM(tokens),0),COUNT(*) FROM {source} WHERE stamp>? AND stamp<=?',(start,end)).fetchone()


REFERENCE_BADGE_MIN=5
REFERENCE_BADGE_DROP=15
REFERENCE_BASELINE_DROP=20
REFERENCE_SWING_LIMIT=10
STRICT_BADGE_REMAINING=70
SEGMENT_DROP=5
SEGMENT_MIN_PAIRS=3
SEGMENT_MAX_GAP=6*3600


def quota_segments(db,cycle,known_by=None,*,scoped=False,gaps=()):
    """Use disjoint intervals; a reset, correction or observation gap breaks the anchor."""
    from bisect import bisect_left,bisect_right
    from quota_workload import profile
    segments=[];anchor=None;last=None
    latest_change=max(cycle.get('capacity_changes',()),default=0)
    for sample in cycle['samples']:
        stamp,_,remaining,*_=sample
        if stamp<latest_change:continue
        if last is None or remaining>min(last[1],anchor[1])+1:
            anchor=(stamp,remaining)
        elif stamp-last[0]>SEGMENT_MAX_GAP:
            # Restart timing across a gap without reclaiming a rounded point.
            anchor=(stamp,min(remaining,anchor[1]))
        last=(stamp,remaining)
        # A one-point rebound can repeat after each segment. Keep the previous
        # endpoint so the same quota drop is counted only once.
        drop=anchor[1]-remaining
        if drop<SEGMENT_DROP:continue
        start=anchor[0];anchor=last
        if remaining<=0:continue  # The meter clips at zero; the interval's real drop is unknown.
        # Consume the drop before skipping a gap. Never bridge it with the
        # next interval, or trust either interval sharing an uncertain endpoint.
        if gaps and bisect_left(gaps,start)<bisect_right(gaps,stamp):continue
        workload=profile(db,start,stamp,known_by,scoped=scoped)
        tokens=workload['tokens'] or token_span(db,start,stamp,scoped=scoped)[0]
        if tokens<=0:continue
        segments.append(dict(start=start,end=stamp,drop=drop,tokens=tokens,total=tokens*100/drop,low=tokens*100/(drop+1),
                             high=tokens*100/(drop-1),workload=workload))
    return segments


def segment_totals(segments):
    totals={key:median(s[key] for s in segments) for key in ('total','low','high')}
    if len(segments)>1:
        low,_,high=quantiles([s['total'] for s in segments],n=4,method='inclusive')
        totals['low']=min(low,totals['low']);totals['high']=max(high,totals['high'])
    return {key:round(value) for key,value in totals.items()}


def matched_totals(segments):
    ordered=sorted(segments,key=lambda s:s['start'])
    # Shared endpoints cancel their rounding error. Each disconnected run
    # still contributes up to one percentage point of uncertainty.
    runs=1+sum(a['end']!=b['start'] for a,b in zip(ordered,ordered[1:]))
    tokens=sum(s['tokens'] for s in ordered)
    drop=sum(s['drop'] for s in ordered)
    center=median(s['total'] for s in ordered)
    return dict(total=center,low=min(center,tokens*100/(drop+runs)),
                high=max(center,tokens*100/(drop-runs)))


def usable_workload(segment):
    profile=segment['workload']
    return profile.get('complete') and '未识别模型' not in profile.get('models',{})


def match_segments(current,previous):
    """Maximum one-to-one matching of workload profiles, independent of estimated capacity."""
    from quota_workload import mismatch
    current=[s for s in current if usable_workload(s)]
    previous=[s for s in previous if usable_workload(s)]
    links=[[j for j,b in enumerate(previous) if not mismatch(a,b)] for a in current]
    assigned={}

    def place(i,seen):
        for j in links[i]:
            if j not in assigned and j not in seen:
                assigned[j]=i
                return True
        for j in links[i]:
            if j in seen:continue
            seen.add(j)
            if place(assigned[j],seen):
                assigned[j]=i
                return True
        return False

    for i in range(len(current)):place(i,set())
    return [(current[i],previous[j]) for j,i in assigned.items()]


def _missing_workload(segments):
    missing={f for s in segments for f in s['workload'].get('missing',())}
    fields=[]
    if '速度档位' in missing:fields.append('速度')
    if '推理档位' in missing:fields.append('推理')
    if fields:return '缺少'+'和'.join(fields)+'档位记录'
    return '缺少模型或缓存记录'


def matched_comparison(current,history):
    result=dict(pairs=0,reason='尚无同套餐、同重置类型的可比周期',blocked='baseline')
    if not current.get('plan'):return dict(result,reason='缺少套餐记录',blocked='records')
    if current.get('corrected') or current.get('rise_pending') or not current.get('complete') or not current.get('fresh'):
        return dict(result,reason='额度读数或用量记录尚未稳定',blocked='pending')
    segments=current['segments']
    history=list(history)
    if not history:
        return dict(result,reason='当前账号还没有可对照的已结束周期')
    usable=sum(bool(usable_workload(s)) for s in segments)
    for index,old in enumerate(history):
        if old.get('plan') and old['plan']!=current['plan']:
            if not index:result['reason']='套餐已变更，等待新套餐的可比周期'
            break
        if not index and old.get('plan')==current['plan']:
            if 'changed' in (old['kind'],current['kind']):
                result['reason']='有一轮重置类型尚未确认'
            elif (old['kind']=='extra')!=(current['kind']=='extra'):
                result['reason']='两轮重置类型不同，暂无同类周期可对照'
            elif not old.get('complete') or old.get('corrected') or old.get('rise_pending'):
                result['reason']='上一周期读数或用量记录不完整'
        if (not old.get('closed') or not old.get('complete') or old.get('corrected') or old.get('rise_pending')
                or old.get('plan')!=current['plan'] or 'changed' in (old['kind'],current['kind'])
                or (old['kind']=='extra')!=(current['kind']=='extra')):continue
        if not segments:
            return dict(result,reason='等待一段至少消耗 5 个百分点的有效记录',blocked='pending')
        if not usable:
            return dict(result,reason='本轮'+_missing_workload(segments),blocked='records')
        prior=old.get('segments',[])
        pairs=match_segments(segments,prior)
        if len(pairs)<SEGMENT_MIN_PAIRS:
            if len(pairs)<result['pairs']:continue
            if len(segments)>=SEGMENT_MIN_PAIRS and usable<SEGMENT_MIN_PAIRS:
                reason='本轮部分片段'+_missing_workload(segments)
                block='records'
            elif len(prior)<SEGMENT_MIN_PAIRS:
                reason='对照周期的有效片段不足'
                block='baseline'
            elif sum(bool(usable_workload(s)) for s in prior)<SEGMENT_MIN_PAIRS:
                reason='对照周期'+_missing_workload(prior)
                block='records'
            else:
                reason='相近用法的片段不足'
                block='pending'
            result=dict(pairs=len(pairs),reason=reason,blocked=block)
            continue
        estimates=[a['total']/b['total']-1 for a,b in pairs]
        a=matched_totals([a for a,_ in pairs]);b=matched_totals([b for _,b in pairs])
        low=100*(a['low']/b['high']-1)
        high=100*(a['high']/b['low']-1)
        sign=1 if low>0 and min(estimates)>0 else -1 if high<0 and max(estimates)<0 else 0
        return dict(pairs=len(pairs),baseline_id=old['id'],baseline_start=old['start'],current=a,previous=b,
                    change=100*(a['total']/b['total']-1),low=low,high=high,sign=sign,
                    reason='' if sign else '片段涨跌方向不一致或估算范围重叠')
    return result


def recent_reference_totals(db,samples,drop,estimate,*,scoped=False):
    """Three cumulative readings across at least four observed quota points."""
    totals=[estimate]
    first=samples[0]
    for stamp,_,remaining,*_ in reversed(samples[:-1]):
        covered=first[2]-remaining
        if covered>drop-2*len(totals):continue
        if covered<5:break
        tokens,_=token_span(db,first[0],stamp,scoped=scoped)
        if tokens<=0:break
        totals.append(round(tokens*100/covered))
        if len(totals)==3:break
    return totals


def summarize_cycles(db,now=None,complete=True,pending=False,*,segmented=False,speed_evidence=True,
                     periods=None,gaps=(),owner=None,prefix=()):
    from quota_workload import profile
    from bisect import bisect_left,bisect_right
    now=time.time() if now is None else now
    scoped=periods is not None
    source='quota_filtered_usage' if scoped else 'usage'
    if not scoped:
        rows=db.execute('''SELECT stamp,deadline,remaining,source,plan,boundary,reset_kind
            FROM quota_observations WHERE stamp<=? ORDER BY stamp,source''',(now,)).fetchall()
        periods=partition(rows)
    result=[dict(item) for item in prefix]
    for c in periods[len(prefix):]:
        samples=c['samples']
        if not samples:continue
        first,last=samples[0],samples[-1]
        # Keep the original deadline for partitioning and identity. Closing
        # a cycle must not revert its last accepted reset time to the first estimate.
        reset_at=last[1]
        closed=c['closed'] or reset_at<=now
        end=c['end'] or min(now,reset_at)
        # A transition event belongs to the new period. Current observations
        # include the last sample, while a closed interval excludes its end.
        upper='<' if closed else '<='
        gap=(bisect_left if closed else bisect_right)(gaps,end)>bisect_left(gaps,c['start'])
        reliable=bool(complete and not pending and not gap)
        used,records=db.execute(f'''SELECT COALESCE(SUM(tokens),0),COUNT(*) FROM {source}
            WHERE stamp>=? AND stamp{upper}?''',(c['start'],end)).fetchone()
        observed,observed_records=token_span(db,first[0],last[0],scoped=scoped)
        drop=first[2]-last[2]
        fresh=closed or now-last[0]<=900
        rise_pending=bool(c.get('rise_candidate'))
        reference_valid=bool(reliable and fresh and not rise_pending and
            not c.get('corrected') and drop>=1 and observed>0)
        valid=reference_valid and drop>=5
        estimate=round(observed*100/drop) if valid else None
        mix=token_span(db,first[0],last[0],True,scoped=scoped)
        model=mix[0][0] if mix else ''
        share=(mix[0][1]/observed if mix and observed else 0)
        known=bool(mix) and all(x[4] for x in mix)
        output=sum(x[3] or 0 for x in mix)/observed if observed and known else None
        # Wide observation coverage and stable workload are needed to compare.
        eligible=bool(valid and drop>=20 and len({s[2] for s in samples})>=3 and
            model and model!='未识别模型' and share>=.7 and known)
        recent=recent_reference_totals(db,samples,drop,estimate,scoped=scoped) if not segmented and c is periods[-1] and not closed and valid and drop>=REFERENCE_BADGE_DROP else []
        cycle_id=c['id'] if owner is None else f"{owner}/{c['id']}"
        previous_plan=result[-1]['plan'] if owner is not None and result and result[-1]['plan']!=c['plan'] else ''
        result.append(dict(id=cycle_id,start=c['start'],end=end,through=last[0],reset_at=reset_at,interval_version=2,
            first_observed=first[0],previous_plan=previous_plan,
            kind=c['kind'],closed=closed,remaining=last[2],used=used,records=records,
            estimated_total=estimate,per_percent=estimate/100 if estimate else None,
            reference_total=round(observed*100/drop) if reference_valid else None,
            recent_reference_totals=recent,
            estimate_low=round(observed*100/(drop+1)) if valid else None,
            estimate_high=round(observed*100/max(1,drop-1)) if valid else None,
            observed_tokens=observed,drop=round(max(0,drop),1),sample_count=len(samples),distinct_readings=len({s[2] for s in samples}),
            complete=reliable,fresh=fresh,corrected=bool(c.get('corrected')),rise_pending=rise_pending,
            capacity_factor=c.get('capacity_factor',1),capacity_changes=c.get('capacity_changes',[]),
            model=model,model_share=share,output_share=output,plan=c['plan'],eligible=eligible,
            workload={} if segmented else profile(db,first[0],last[0],scoped=scoped),
            change=None,baseline=None,comparison_scope='previous',comparison_reason='尚无上一周期记录'))
        if (owner is not None and c['kind']=='extra' and len(result)>1 and not previous_plan
                and result[-2]['through']<first[0]):
            result[-1]['rise_span']=(result[-2]['through'],first[0])
        if gap:result[-1]['unassigned']=True
        if segmented:
            # A local attribution gap disqualifies comparisons for the whole
            # cycle. Only capacity may use other, independently observed spans.
            can_estimate=complete and not pending and fresh and not rise_pending and not c.get('corrected')
            segments=quota_segments(db,c,now if speed_evidence else None,scoped=scoped,
                                    gaps=gaps if gap else ()) if can_estimate else []
            totals=segment_totals(segments) if segments else {}
            recent=[round(median(s['total'] for s in segments[:end]))
                    for end in range(max(1,len(segments)-2),len(segments)+1)] if reliable else []
            result[-1].update(segments=segments,segment_drop=sum(s['drop'] for s in segments),
                estimated_total=totals.get('total'),per_percent=totals['total']/100 if totals else None,
                reference_total=totals.get('total') if reliable else None,
                estimate_low=totals.get('low'),estimate_high=totals.get('high'),
                recent_reference_totals=recent)
    compare_cycles(result,unchanged=len(prefix))
    return list(reversed(result))


def capacity_reference(current,previous,pending=False):
    """Descriptive difference under each cycle's usage, never a quota verdict."""
    result=dict(change=None,reason='',preliminary=False)
    if pending:return dict(result,reason='历史记录整理中')
    if not current or not previous:return dict(result,reason='尚无上一周期估算')
    if not previous.get('closed'):return dict(result,reason='上一周期尚未结束')
    if not current.get('plan') or current.get('plan')!=previous.get('plan'):
        return dict(result,reason='两轮套餐不同或套餐记录缺失')
    values=[]
    for cycle,min_drop in ((current,1),(previous,5)):
        value=cycle.get('estimated_total')
        if min_drop==1 and value is None:value=cycle.get('reference_total')
        if (cycle.get('estimate_as_of') or not cycle.get('complete') or not cycle.get('fresh') or cycle.get('corrected') or
                cycle.get('rise_pending') or cycle.get('drop',0)<min_drop or
                not isinstance(value,(int,float)) or isinstance(value,bool) or
                not math.isfinite(value) or value<=0):
            return dict(result,reason='两轮需有完整、有效的容量估算')
        values.append(value)
    return dict(change=round((values[0]/values[1]-1)*100,1),
                reason='两轮各按当轮用法估算，差异也会受模型和档位影响',
                preliminary=any(c.get('drop',0)<20 for c in (current,previous)))


def current_reference(current,previous,pending=False):
    """Gate the live number independently of descriptive historical estimates."""
    reference=capacity_reference(current,previous,pending)
    if reference['change'] is None:return reference
    drop=current.get('segment_drop',current['drop'])
    if drop<REFERENCE_BADGE_DROP:
        observing=f'已观察 {drop:g} / {REFERENCE_BADGE_DROP} 个百分点。'
    elif previous.get('segment_drop',previous['drop'])<REFERENCE_BASELINE_DROP:
        observing='对照周期的有效观测不足，差异暂不稳定。'
    else:
        base=previous['estimated_total']
        changes=[(total/base-1)*100 for total in current.get('recent_reference_totals',())]
        if len(changes)==3:
            low,high=min(changes),max(changes)
            if low>-REFERENCE_BADGE_MIN and high<REFERENCE_BADGE_MIN:return reference
            if (low>0 or high<0) and high-low<=REFERENCE_SWING_LIMIT:return reference
        observing=f'已观察 {drop:g} 个百分点。等待最近三次估算方向一致、波动收窄。'
    return dict(reference,change=None,observing=observing)


def cycle_label(cycle):
    from reset_watch import local_time
    start=local_time(cycle.get('start'))
    return start+' 开始的周期' if start else '上一周期'


def comparison_baseline(current,history):
    """Use the nearest qualified cycle in the current plan's history."""
    from quota_workload import mismatch
    reason='尚无上一周期记录'
    for index,old in enumerate(history):
        if old.get('plan') and old['plan']!=current['plan']:
            if index==0:reason='套餐已变更，暂不比较'
            break
        if not old.get('closed') or not old.get('eligible') or not old.get('complete') or old.get('corrected') or not old.get('plan'):
            blocked='上一周期记录不足，暂不比较'
        elif (old['kind']=='extra')!=(current['kind']=='extra') or 'changed' in (old['kind'],current['kind']):
            blocked='上一周期的重置类型不同，暂不比较'
        elif old['model']!=current['model'] or abs(old['model_share']-current['model_share'])>.15:
            blocked='上一周期的主模型或使用比例不同，暂不比较'
        elif old.get('output_share') is None or current.get('output_share') is None or abs(old['output_share']-current['output_share'])>.1:
            blocked='上一周期的输入输出比例不同，暂不比较'
        else:
            blocked=mismatch(current,old)
            if not blocked:return old,''
        if index==0:reason=blocked
    return None,reason


def compare_cycles(result,*,unchanged=0):
    """Re-evaluate persisted records. Only a verified same-process prefix can skip matching."""
    for i in range(unchanged,len(result)):
        item=result[i]
        reference=capacity_reference(item,result[i-1] if i else None)
        item.update(reference_change=reference['change'],reference_reason=reference['reason'],
                    reference_preliminary=reference['preliminary'])
        item.update(change=None,baseline=None,comparison_block='',comparison_scope='previous',comparison_version=1)
        item.pop('baseline_count',None);item.pop('baseline_cycle_id',None)
        item['comparison_reason']='尚无上一周期记录'
        if 'segments' in item:
            match=matched_comparison(item,reversed(result[:i]))
            item.update(segment_comparison=match,comparison_version=2,comparison_reason=match['reason'])
            if match.get('sign'):
                item.update(change=round(match['change'],1),baseline=match['previous']['total'],
                            baseline_count=match['pairs'],baseline_cycle_id=match['baseline_id'],
                            comparison_reason=f"基于 {match['pairs']} 对相近用法片段")
            continue
        if not item['plan']:
            item['comparison_reason']='套餐记录不足，暂不比较';continue
        if not item['eligible']:
            if not item['complete']:reason='历史记录尚未完整，暂不比较'
            elif not item['fresh']:reason='额度记录待刷新，暂不比较'
            elif item['rise_pending']:reason='额度回升待确认，暂不比较'
            elif item['corrected']:reason='额度读数曾回升，本轮暂不比较'
            elif item['drop']<20:reason=f"再记录 {20-item['drop']:g} 个百分点后可比较"
            elif item['distinct_readings']<3:reason='需至少 3 个不同余额读数后比较'
            elif not item['model'] or item['model']=='未识别模型' or item['output_share'] is None:reason='模型或输入输出记录不完整'
            elif item['model_share']<.7:reason='模型混用较多，主模型占比需达到 70%'
            else:reason='有效用量记录不足，暂不比较'
            item['comparison_reason']=reason
            continue
        old,blocked=comparison_baseline(item,reversed(result[:i]))
        if old is None:
            item['comparison_reason']=blocked
            if blocked.startswith(('缺少','使用条件','模型使用','缓存或','速度或')):
                item['comparison_block']=blocked
            continue
        base=old['estimated_total']
        reference=capacity_reference(item,old)
        item.update(change=round((item['estimated_total']/base-1)*100,1),baseline=base,
            comparison_reason='相近用法下，较'+cycle_label(old),baseline_count=1,baseline_cycle_id=old['id'],
            reference_change=reference['change'],reference_reason=reference['reason'],reference_preliminary=reference['preliminary'])


def snapshot(db,cycle,now,complete,progress):
    if cycle:
        store(db,cycle['through'],cycle['reset_at'],cycle['remaining'],'live',plan=cycle.get('plan',''),
            boundary=cycle['start'] if cycle['start_source']=='detected' else None,
            reset_kind=cycle.get('reset_kind',''))
    cycles=summarize_cycles(db,now,complete and not progress['errors'],progress['pending'],segmented=True)
    cached=dict(db.execute('SELECT id,record FROM quota_cycle_snapshots'))
    restored=False
    for i,item in enumerate(cycles):
        if item['closed'] and item['complete']:
            record=json.dumps(item,separators=(',',':'))
            if cached.get(item['id'])!=record:
                db.execute('INSERT OR REPLACE INTO quota_cycle_snapshots VALUES(?,?)',(item['id'],record))
        elif item['closed'] and item['id'] in cached:
            try:
                record=json.loads(cached[item['id']])
                # An older partition can share the ID but cover a different span.
                if not isinstance(record,dict) or any(
                    record.get(key)!=item[key] for key in ('start','end','reset_at','interval_version')
                ):continue
                cycles[i]=dict(record,cached=True)
                restored=True
                if cycles[i].get('comparison_scope')!='previous':
                    cycles[i].update(change=None,baseline=None,comparison_reason='历史对比口径待刷新')
            except (ValueError,TypeError):pass
    # Old snapshots retain factual capacity, not pre-policy comparison results.
    if restored:compare_cycles(list(reversed(cycles)))
    partial=not complete or bool(progress['errors'])
    return dict(cycles=cycles,anomaly=anomaly(cycles,now) if not partial and not progress['pending'] else None,
        pending=progress['pending'],partial=partial)


def anomaly(cycles,now=None,decline_threshold=10,increase_threshold=15):
    """Compare the preceding cycle, with independent change thresholds."""
    now=time.time() if now is None else now
    if len(cycles)<2:return None
    current=cycles[0]
    if current.get('estimate_as_of') or current['closed'] or not 0<=now-current['through']<=900:return None
    if current['remaining']>STRICT_BADGE_REMAINING:return None
    if 'segments' in current:
        match=current.get('segment_comparison') or matched_comparison(current,cycles[1:])
        if not match.get('sign'):return None
        change=round(match['change'],6)
        if -decline_threshold<change<increase_threshold:return None
        note=segment_hover(current,match)
        return dict(change=round(change,1),current=match['current']['total'],previous=match['previous']['total'],
                    through=current['through'],reset_at=current['reset_at'],plan=current['plan'],
                    cycle=current['id'],remaining=current['remaining'],comparison_version=2,
                    baseline_cycle_id=match['baseline_id'],text=f'推测容量 {change:+.0f}%',hover_note=note,
                    description=note+'\n相近用法下的 Token 容量推测，仍可能受其他设备用量影响。')
    if not current['eligible'] or not current['complete'] or current.get('corrected') or not current.get('plan'):return None
    previous,_=comparison_baseline(current,cycles[1:])
    if previous is None:return None
    estimate=current['estimated_total'];base=previous['estimated_total']
    if not estimate or not base:return None
    change=round((estimate/base-1)*100,6)
    if -decline_threshold<change<increase_threshold:return None
    if current['estimate_low']<=previous['estimate_high'] and previous['estimate_low']<=current['estimate_high']:return None
    return dict(change=round(change,1),current=estimate,previous=base,through=current['through'],
        reset_at=current['reset_at'],plan=current['plan'],cycle=current['id'],remaining=current['remaining'],
        comparison_version=1,text=f"推测容量 {change:+.0f}%",
        baseline_cycle_id=previous['id'],hover_note=f"对照 {cycle_label(previous)}\n相近用法下的 Token 容量推测。",
        description=f"相近使用条件下，本轮推测 Token 容量较{cycle_label(previous)}{'少' if change<0 else '多'} {abs(change):.1f}%。两轮均观察至少20个百分点，已检查模型分布、缓存、输入输出及速度和推理档位。\n仍会受任务差异和其他设备使用影响，不是官方额度变动确认。")


def visible_anomaly(snapshot,windows,now=None,decline_threshold=10,increase_threshold=15):
    """Do not display an older-cycle warning while new quota/Token data arrive."""
    now=time.time() if now is None else now
    snapshot=snapshot or {};history=snapshot.get('quota_history') or {};warning=history.get('anomaly')
    if history.get('conflict') or ('active' in history and not history['active']):return None
    if history.get('cycles'):
        warning=anomaly(history['cycles'],now,decline_threshold,increase_threshold)
    if warning and warning.get('comparison_version') not in (1,2):return None
    if not warning or -decline_threshold<warning.get('change',0)<increase_threshold or any(snapshot.get(k) for k in ('partial','unavailable','refresh_failed')):return None
    if history.get('pending') or history.get('partial'):return None
    week=next((w for w in windows if w.get('name')=='一周'),None)
    if not week or week.get('plan')!=warning['plan']:return None
    from reset_watch import epoch
    deadline=epoch(week.get('resetsAt'))
    if not deadline or deadline<=now or abs(deadline-warning['reset_at'])>1800:return None
    remaining=week.get('remaining')
    if 'remaining' in week and remaining is None:return None
    if remaining is not None and remaining>warning.get('remaining',100)+5:return None
    if remaining is not None and remaining>STRICT_BADGE_REMAINING:return None
    if not 0<=now-warning['through']<=900:return None
    return warning


def segment_hover(current,match=None,reason=''):
    from token_calendar import compact_tokens
    match=match or current.get('segment_comparison',{})
    n=len(current.get('segments',()))
    observed=current.get('segment_drop',current.get('drop',0))
    lines=[f"有效观察 {observed:g} 个百分点，{n} 个片段"]
    if current.get('estimate_low') and current.get('estimate_high'):
        low,high=(compact_tokens(current[key]) for key in ('estimate_low','estimate_high'))
        lines.append(f'本轮估算 {low}–{high} Token')
    else:lines.append('估算范围待积累')
    pairs=match.get('pairs',0)
    if 'low' in match:
        lines.append(f"{pairs} 对相近片段 · 差异 {match['low']:+.0f}% 至 {match['high']:+.0f}%")
    elif match.get('blocked')!='baseline':lines.append(f'相近片段 {pairs}/{SEGMENT_MIN_PAIRS} 对')
    if reason:lines.append(reason.rstrip('。')+'。')
    if match.get('blocked')=='baseline' and n:
        missing=sum(not usable_workload(s) for s in current['segments'])
        if missing:lines.append(f'本轮有 {missing} 段'+_missing_workload(current['segments'])+'。')
    return '\n'.join(lines)


def visible_quota_change(snapshot,windows,now=None,decline_threshold=10,increase_threshold=15):
    """One display badge: qualified alert first, descriptive reference second.

    Reference values never enter the anomaly/notification pipeline.
    """
    alert=visible_anomaly(snapshot,windows,now,decline_threshold,increase_threshold)
    if alert:return alert
    now=time.time() if now is None else now
    snapshot=snapshot or {};history=snapshot.get('quota_history') or {}
    if history.get('conflict') or ('active' in history and not history['active']):return None
    if any(snapshot.get(k) for k in ('partial','unavailable','refresh_failed')) or history.get('pending') or history.get('partial'):return None
    cycles=history.get('cycles') or []
    if not cycles:return None
    current=cycles[0];previous=cycles[1] if len(cycles)>1 else None
    if current.get('closed') or not 0<=now-current.get('through',0)<=900:return None
    segmented='segments' in current
    if not segmented and previous is None:return None
    baseline,reason=comparison_baseline(current,cycles[1:]) if not segmented and current.get('eligible') else (None,current.get('comparison_reason',''))
    previous=baseline or previous
    reference=current_reference(current,previous)
    observing=reference.get('observing')
    if not segmented and not observing and (reference['change'] is None or abs(reference['change'])<REFERENCE_BADGE_MIN):return None
    week=next((w for w in windows if w.get('name')=='一周'),None)
    if not week or week.get('plan')!=current.get('plan'):return None
    from reset_watch import epoch
    deadline=epoch(week.get('resetsAt'));reset=current.get('reset_at')
    if not deadline or deadline<=now or not reset or abs(deadline-reset)>1800:return None
    remaining=week.get('remaining')
    if 'remaining' in week and remaining is None:return None
    if remaining is not None and remaining>current.get('remaining',100)+5:return None
    if segmented:
        if not current.get('complete') or not current.get('fresh'):return None
        if current.get('drop',0)<1 and not current.get('rise_pending'):return None
        match=current.get('segment_comparison',{})
        if match.get('sign'):
            reason=('周剩余降到 70% 后再判断涨跌' if max(current['remaining'],remaining or 0)>STRICT_BADGE_REMAINING
                    else '相近片段差异未达到提醒门槛')
        else:reason=match.get('reason') or reference['reason']
        change=reference['change']
        status='观察中'
        if change is not None and abs(change)<REFERENCE_BADGE_MIN:
            change=None
            status='差异小'
            reason+=f'。参考差异不足 {REFERENCE_BADGE_MIN}%'
        elif change is None:
            if reference.get('observing'):
                if previous.get('segment_drop',previous['drop'])<REFERENCE_BASELINE_DROP:
                    status='待对照'
                    reason='对照周期的有效观测不足'
                else:
                    reason=reference['observing'].rstrip('。')+'。'+reason
            elif match.get('blocked')=='baseline':
                status='待对照'
            elif match.get('blocked')=='records':
                status='缺记录'
        note=segment_hover(current,match,reason)
        if reference['change'] is not None:note+='\n参考值按两轮各自用法估算。'
        return dict(kind='reference',change=change,reference_value=reference['change'],
                    status=status,preliminary=reference['preliminary'],hover_note=note,
                    description=note+'\n点击查看额度详情。')
    if observing:
        return dict(kind='reference',change=None,hover_note=observing,
                    description=observing+'点击查看额度详情。')
    if baseline:
        change=(current['estimated_total']/baseline['estimated_total']-1)*100
        if max(current['remaining'],remaining if remaining is not None else 0)>STRICT_BADGE_REMAINING:
            reason='周剩余降到 70% 后再判断涨跌'
        elif -decline_threshold<round(change,6)<increase_threshold:reason='差异未达到提醒门槛'
        else:reason='两轮估算范围仍有重叠'
    label='初步参考差异' if reference['preliminary'] else '参考差异'
    detail='额度只下降了少量百分点，读数取整会放大差异。' if current['drop']<5 else '两轮各按当轮用法估算。'
    return dict(kind='reference',change=reference['change'],preliminary=reference['preliminary'],
                hover_note=f"对照 {cycle_label(previous)}\n"+(reason.rstrip('。')+'。' if reason else detail),
                description=f"{label} {reference['change']:+.1f}%，对照{cycle_label(previous)}。\n"
                + (reason.rstrip('。')+'。\n' if reason else '')
                + detail+'点击查看额度详情。')


def inherit_live_plan(windows,live,observed):
    """Recent logs may omit planType; keep a same-window API plan for 3 minutes."""
    if not live or not 0<=observed-live[1]<=180:return windows
    from reset_watch import epoch
    result=[]
    for item in windows:
        item=dict(item);deadline=epoch(item.get('resetsAt'))
        old=next((w for w in live[0] if w['name']==item['name']),None)
        previous=epoch(old.get('resetsAt')) if old else None
        if not item.get('plan') and old and old.get('plan') and deadline and previous and abs(deadline-previous)<=1800:
            item['plan']=old['plan']
        result.append(item)
    return result
