"""One B authority; each peer applies only its own actor intents."""
from .protocol import Rejected,canonical


class CoopRuntime:
    def __init__(self,bridge,transport,player_peers,deliver,report_handler=None):
        self.bridge,self.transport=bridge,transport
        self.player_peers,self.deliver=player_peers,deliver
        self.report_handler=report_handler
        if transport.peer==transport.authority:
            bridge.intent_dispatch=self.dispatch
        else:
            bridge.rules_authority=False  # no second B reducer on a follower

    def process_event(self,event):
        if self.transport.peer!=self.transport.authority:
            raise Rejected("only_team_authority_runs_gameplay_rules")
        if event.get("authority")!=self.transport.authority or event.get("team")!=self.transport.team or event["run"]!=self.transport.run:
            raise Rejected("canonical_event_authority_identity_mismatch")
        return self.bridge.handle_event(event)

    def dispatch(self,intent,*,now_ms):
        rejected=self.bridge.current_rejection(intent,execution=False)
        if rejected:return rejected
        target=self.player_peers.get(intent["player"])
        if target is None:return self.bridge._ack(intent,"unsupported",reason="stable_player_peer_binding_unavailable")
        if target==self.transport.peer:return self._apply_local_intent(intent,now_ms)
        confirmed=self.bridge.has_confirmed_receipt(intent)
        if not confirmed:
            rejected=self.bridge.current_rejection(intent)
            if rejected:return rejected
        envelope=self.transport.enqueue("intent",intent,target=target,time_ms=now_ms)
        try:
            ack=self.deliver(target,envelope)
        except (OSError,TimeoutError) as exc:
            return self.bridge._ack(intent,"failed",reason="peer_delivery_pending:"+str(exc))
        spec=self.bridge.contract.spec["ack"]
        if not isinstance(ack,dict) or ack.get("intent_id")!=intent["id"] or ack.get("status") not in spec["statusValues"] or ack.get("origin")!=self.bridge.backend.origin:
            raise Rejected("peer_ack_contract_mismatch")
        self.transport.delivered(envelope["sequence"],ack,target=target)
        if not confirmed:
            self.bridge.store.db.execute("UPDATE intents SET state='complete',ack=? WHERE id=?",(canonical(ack),intent["id"]))
        return ack

    def receive(self,envelope,*,execute=True,now_ms=None):
        seen=self.bridge.store.db.execute("SELECT 1 FROM inbox WHERE run=? AND source=? AND sequence=?",(envelope.get("run"),envelope.get("source"),envelope.get("sequence"))).fetchone()
        clock=envelope.get('sent_time_ms',0) if now_ms is None else now_ms
        if type(clock) is not int or clock<envelope.get('sent_time_ms',0):raise Rejected('invalid_authority_delivery_clock')
        def reduce(kind,message):
            if kind=='intent' and not execute:
                return self.bridge._ack(message,'stale',reason='authority_superseded_before_delivery')
            return self._receive(kind,message,clock,envelope.get('source'))
        result=self.transport.accept(envelope,reduce)
        if envelope.get("kind")=="intent":
            if not execute:return self.bridge._ack(envelope['message'],'stale',reason='authority_superseded_before_delivery')
            rejected=self.bridge.current_rejection(envelope["message"],execution=False)
            if rejected:return rejected
            if seen:
                # Transport cached a delivery receipt, not a fresh observation.
                # Reconcile without running the peer's B reducer or applying twice.
                return self._apply_local_intent(envelope["message"],clock)
        return result

    def _apply_local_intent(self,intent,now_ms):
        if intent.get('kind')=='attachment.replace' and intent.get('item'):
            try:local=self.bridge.identities.item(intent['item'])
            except Rejected:local=None
            revision=intent.get('expected',{}).get('item_revision')
            if (not local or local.get('owner')!=intent['player'] or
                revision is not None and local.get('revision')!=revision):
                # The recipient must establish its own verified item alias and
                # current owner/revision. Do not turn temporary missing evidence
                # into an irreversible stale receipt or a guessed alias.
                return self.bridge._ack(intent,'unsupported',reason='verified_recipient_item_binding_unavailable')
        return self.bridge.apply(intent,now_ms=now_ms)

    def _receive(self,kind,message,now_ms,source=None):
        if kind=="intent":
            if self.player_peers.get(message["player"])!=self.transport.peer:
                raise Rejected("intent_targets_other_peer_actor")
            self.bridge.note_revision(message)
            return self._apply_local_intent(message,now_ms)
        if kind=="event":
            return self.process_event(message)
        if kind=='observation' and self.report_handler:
            return self.report_handler(source,message,now_ms)
        # Reports are observations, never automatically promoted to semantic
        # events or used to draw another client's random choices.
        return {"status":"unavailable","reason":"native_report_normalizer_not_bound"}
