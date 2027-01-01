"""Local calendar periods shared by report navigation and cost queries."""
from calendar import monthrange
from datetime import date, timedelta
from math import ceil, floor

MONTH='30d'
WEEK='7d'
DAY='yesterday'
CALENDAR_PERIODS=(MONTH,WEEK,DAY)
DAILY_BUCKET_LIMIT=24
_ONE_DAY=timedelta(days=1)


def chart_groups(first,last,period):
    """Inclusive civil-date ranges shared by both cards and the model chart."""
    days=(last-first).days+1
    if period!='all' or days<=DAILY_BUCKET_LIMIT:
        return [(d,d) for d in (first+timedelta(days=i) for i in range(days))],'按天'

    # Keep divisions fixed within each month as new readings arrive. A 31st
    # belongs to the last ten-day or half-month group, never to the next month.
    start=first.year*12+first.month-1
    stop=last.year*12+last.month-1
    if stop-start+1<12:
        for step in (2,3,4,5,6,7,10,15):
            if days>DAILY_BUCKET_LIMIT*step and step<10:continue
            groups=[];cursor=first
            while cursor<=last and len(groups)<=DAILY_BUCKET_LIMIT:
                limit=monthrange(cursor.year,cursor.month)[1]
                if step>=10:
                    edges=(*range(step,30,step),limit)
                else:
                    # Use the known length of the month, not the number of
                    # elapsed days. Yesterday's bars should not shift each day.
                    offset=cursor.day-1;length=limit-offset
                    count=ceil(length/step)
                    edges=[offset+ceil(i*length/count) for i in range(1,count+1)]
                for day in edges:
                    if day<cursor.day:continue
                    edge=min(last,cursor.replace(day=day))
                    groups.append((cursor,edge))
                    if edge==last:break
                    cursor=edge+_ONE_DAY
                if edge==last:break
            if len(groups)<=DAILY_BUCKET_LIMIT:
                return groups,{10:'按上中下旬',15:'按上下半月'}.get(step,f'每月内每组最多 {step} 天')

    # Match the calendar even when the first or last group is incomplete.
    for months,label in ((1,'按月'),(2,'按双月'),(3,'按季度'),(6,'按半年'),(12,'按年')):
        if stop//months-start//months<DAILY_BUCKET_LIMIT:break
    else:
        years=(last.year-first.year)//DAILY_BUCKET_LIMIT+1
        return [(max(first,date(y,1,1)),min(last,date(min(last.year,y+years-1),12,31)))
                for y in range(first.year,last.year+1,years)],f'按 {years} 年分组'
    groups=[];cursor=first
    for index in range(start//months,stop//months+1):
        year,month=divmod((index+1)*months,12)
        edge=last if index==stop//months else date(year,month+1,1)-_ONE_DAY
        groups.append((cursor,edge))
        if edge<last:cursor=edge+_ONE_DAY
    return groups,label


def axis_dates(first,last,*,compact=False,reference=None):
    """ISO keys stay intact for sorting, hit testing and date filtering."""
    year=(reference or date.today().isoformat())[:4]
    cut=(2 if compact else 0) if first[:4]!=last[:4] or first[:4]!=year else 5
    return first[cut:].replace('-','/'),last[cut:].replace('-','/')


def date_bounds(period, day):
    if period==MONTH:
        return day.replace(day=1),day.replace(day=monthrange(day.year,day.month)[1])
    if period==WEEK:
        first=day-timedelta(days=day.weekday())
        return first,first+timedelta(days=6)
    return day,day


def range_key(bounds):
    return 'calendar:'+':'.join(day.isoformat() for day in bounds)


def parse_range_key(value):
    if not value.startswith('calendar:'):return None
    return tuple(date.fromisoformat(day) for day in value.split(':')[1:])


def period_text(period, bounds, *, cost=False, full=False, reference=None):
    if bounds is None:return '全部时间'
    first,last=bounds
    cross=first.year!=last.year
    year=cross or first.year!=(reference or date.today()).year
    if period==MONTH:
        if full or not cost:return f'{first.year} 年 {first.month} 月'
        return f'{first.year}.{first.month}' if year else f'{first.month}月'
    if period==DAY:return f'{first.year}.{first.month}.{first.day}'
    sep='.' if cost else '/'
    def part(value,show_year):
        prefix=''
        if show_year:
            digits=str(value.year) if full or cost else f'{value.year%100:02}'
            prefix=digits+sep
        return f'{prefix}{value.month}{sep}{value.day}'
    join='–' if year and not full and not cost else ' – '
    return part(first,year)+join+part(last,cross)


def quota_local_time(stamp, zone=None):
    from PySide6.QtCore import QDateTime, QTimeZone
    if zone is None:zone=QTimeZone.systemTimeZone()
    if not zone.isValid():zone=QTimeZone(QTimeZone.Initialization.LocalTime)
    return QDateTime.fromMSecsSinceEpoch(floor(stamp*1000),zone)


def quota_zone_name(moment):
    from PySide6.QtCore import QLocale, QTimeZone
    name=moment.timeZone().displayName(moment,QTimeZone.NameType.LongName,QLocale.system()).strip()
    return name or 'UTC'+moment.toString('ttt')


def quota_bounds(cycle):
    start=cycle['start']
    end=cycle.get('end') if cycle.get('closed') else cycle.get('reset_at')
    if not end or end<=start:end=max(start,cycle.get('through') or start)
    return start,end


def quota_span(cycle, zone=None):
    start,end=quota_bounds(cycle)
    return quota_local_time(start,zone).toPython(),quota_local_time(end,zone).toPython()


def quota_days(cycle, zone=None):
    start,end=quota_bounds(cycle)
    # A reset exactly at midnight belongs to the next cycle's date.
    first=quota_local_time(start,zone).toPython().date()
    last=quota_local_time(end-1e-6,zone).toPython().date() if end>start else first
    return first,last


def quota_text(cycle, zone=None, *, compact=False):
    first,last=quota_span(cycle,zone)
    cross=first.year!=last.year
    year=cross or first.year<date.today().year
    def part(value,include_year):
        if compact and year:
            prefix=f'{value.year%100:02}.' if include_year else ''
            return f'{prefix}{value.month}.{value.day} {value:%H:%M}'
        return value.strftime('%Y/%m/%d %H:%M' if include_year else '%m/%d %H:%M')
    start=part(first,year)
    if not cycle.get('closed') and (cycle.get('reset_at') or 0)<=cycle['start']:
        return start+' – 至今'
    return start+('–' if compact and year else ' – ')+part(last,cross)
