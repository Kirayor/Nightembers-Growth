"""Explicit, durable stop boundary before shared execution; no native cutover."""
import copy
import json
import uuid

from .protocol import Rejected, canonical


def fence(store, run):
    row=store.db.execute('SELECT body FROM meta WHERE key=?',('team-growth-fence:'+str(run),)).fetchone()
    return json.loads(row[0]) if row else None


class TeamGrowthHandover:
    def __init__(self, stream):
        self.stream=stream
        self.offer=None

    def _request(self):
        return self.stream._get(self.stream._key('handover-request'))

    def begin(self):
        s=self.stream;s._thread()
        if not s.binding or s.account!=s.binding['authority']:raise Rejected('handover_current_authority_required')
        old=self._request()
        if old and old['phase']!='cancelled':return copy.deepcopy(old)
        request=dict(v=1,id=str(uuid.uuid4()),generation=old['generation']+1 if old else 1,
                     binding=copy.deepcopy(s.binding),phase='stopping')
        s._put(s._key('handover-request'),request)
        return copy.deepcopy(request)

    def cancel(self):
        s=self.stream;s._thread()
        if not s.binding or s.account!=s.binding['authority']:raise Rejected('handover_current_authority_required')
        request=self._request()
        if not request:raise Rejected('handover_not_requested')
        if request['phase']=='shared-rules':raise Rejected('shared_rules_cannot_resume_obsolete_local_state')
        request['phase']='cancelled';s._put(s._key('handover-request'),request)
        return copy.deepcopy(request)

    def advance(self, runtime, offers):
        s=self.stream;s._thread()
        if s.binding is None:self.offer=None;return
        authority=s.binding['authority'];request=self._request()
        if s.account!=authority:
            incoming=(offers.get(authority) or {}).get('request')
            if incoming is None:self.offer=None;return
            if (incoming.get('v')!=1 or incoming.get('binding')!=s.binding or
                incoming.get('phase') not in ('stopping','ready','cancelled','shared-rules') or
                type(incoming.get('generation')) is not int or incoming['generation']<1 or
                not isinstance(incoming.get('id'),str)):
                raise Rejected('handover_request_scope_invalid')
            if request and incoming['generation']<request['generation']:return
            if request and incoming['generation']==request['generation']:
                if incoming['id']!=request['id']:raise Rejected('handover_request_collision')
                if request['phase']=='cancelled' and incoming['phase']!='cancelled':return
                if request['phase']=='shared-rules' and incoming['phase']!='shared-rules':return
            request=copy.deepcopy(incoming);s._put(s._key('handover-request'),request)
        if not request:self.offer=None;return
        source=s._source(s.account);run=source['local_run'];key='team-growth-fence:'+run
        stopped=s._get(s._key('handover-stop'));held=fence(s.store,run)
        if request['phase']=='cancelled':
            if held and held['id']==request['id']:
                s.store.db.execute('DELETE FROM meta WHERE key=?',(key,))
            self.offer=dict(request=request if s.account==authority else None,stop=None,gameplay_authorized=False)
            return
        if held and held['id']!=request['id']:
            raise Rejected('handover_prior_stop_requires_cancellation')
        if not held:
            if (runtime.store is not s.store or runtime.account!=s.account or runtime.ingress.run!=run or
                not runtime.backend.snapshot or runtime.backend.scope!=(run,runtime.ingress.players.get(s.account))):
                raise Rejected('handover_runtime_not_ready')
            if s.store.db.execute("SELECT 1 FROM events WHERE json_extract(body,'$.run')=? AND result IS NULL",(run,)).fetchone():
                raise Rejected('handover_local_decision_pending')
            if s.store.db.execute("SELECT 1 FROM intents WHERE json_extract(body,'$.run')=? AND state IN ('applying','uncertain')",(run,)).fetchone():
                raise Rejected('handover_native_outcome_uncertain')
            event=s.store.db.execute("SELECT COALESCE(MAX(rowid),0) FROM events WHERE json_extract(body,'$.run')=?",(run,)).fetchone()[0]
            decision=runtime.rules.db.execute('SELECT COALESCE(MAX(rowid),0) FROM core_decisions WHERE run=?',(run,)).fetchone()[0]
            held=dict(id=request['id'],shared_run=s.binding['run'],source=source,event=event,decision=decision)
            s._put(key,held)
        if not stopped or stopped['id']!=request['id']:
            # No native/game work can run while capture drains committed records.
            # Bound each owner tick; more than 32 records resumes on the next tick.
            s.capture(runtime)
            cursor=s._get(s._key('capture'))
            if cursor and (cursor['event'],cursor['decision'])==(held['event'],held['decision']):
                stopped=copy.deepcopy(held);s._put(s._key('handover-stop'),stopped)
            else:stopped=None
        self.offer=dict(request=request if s.account==authority else None,stop=stopped,gameplay_authorized=False)

    def prepare(self, core, offers):
        s=self.stream;s._thread();request=self._request()
        if not s.binding or s.account!=s.binding['authority'] or not request or request['phase']=='cancelled':
            raise Rejected('handover_current_authority_required')
        if request['phase']=='shared-rules':raise Rejected('shared_rules_handover_already_consumed')
        stops={}
        for source in s.binding['basis']['players']:
            account=source['account'];offer=self.offer if account==s.account else offers.get(account)
            stop=(offer or {}).get('stop');received=s._get(s._key('received',account))
            if (not stop or stop.get('id')!=request['id'] or stop.get('shared_run')!=s.binding['run'] or
                stop.get('source')!=source or not received or
                (stop.get('event'),stop.get('decision'))!=(received['event_through'],received['decision_through'])):
                raise Rejected('handover_stops_or_final_archives_pending')
            stops[account]=stop
        seed=s.bootstrap_rules(core);s.catch_up_rules(core)
        for account,stop in stops.items():
            row=core.db.execute('SELECT body FROM core_team_progress WHERE run=? AND account=?',(s.binding['run'],account)).fetchone()
            progress=json.loads(row[0]) if row else seed['source_cursors'][account]
            if (progress['event'],progress['decision'])!=(stop['event'],stop['decision']):
                raise Rejected('handover_rules_not_at_stop_boundary')
        request['phase']='ready';request['stops']=stops;s._put(s._key('handover-request'),request)
        return dict(status='stopped_and_caught_up',id=request['id'],stops=stops,gameplay_authorized=False)
