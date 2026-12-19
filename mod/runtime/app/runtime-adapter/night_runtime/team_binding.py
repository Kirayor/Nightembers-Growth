"""Journal a fixed-authority proposal, then require current echoes from all peers.

This names the shared coordination scope. It does not rewrite local growth runs,
admit native events, or start TeamService effects.
"""
import copy
import json
import time
import uuid

from . import REVISION
from .protocol import Rejected, canonical


class TeamBinding:
    def __init__(self, store, account, authority, members, *, profile='vanilla', clock=time.monotonic):
        self.store=store;self.account=account;self.authority=authority;self.members=set(members)
        if account not in self.members or authority not in self.members or not 2<=len(self.members)<=3:
            raise ValueError('binding_requires_fixed_member_authority')
        self.profile=profile;self.clock=clock;self.accepted=None;self.expires=0
        self.offer=dict(authority=authority,proposal=None)

    def pause(self):
        self.accepted=None;self.expires=0;self.offer=dict(authority=self.authority,proposal=None)

    def current(self):
        return copy.deepcopy(self.accepted) if self.clock()<self.expires else None

    def _valid(self, proposal, basis):
        if not isinstance(proposal,dict) or set(proposal)!={'v','authority','basis','run','team','term'}:return False
        if proposal['v']!=2 or proposal['authority']!=self.authority or proposal['basis']!=basis or proposal['term']!=1:return False
        try:
            identifier=str(uuid.UUID(proposal['run'].removeprefix('run:')))
            return proposal['run']=='run:'+identifier and proposal['team']=='team:'+identifier
        except (ValueError,TypeError,AttributeError):return False

    def advance(self, identity, offers, *, expires):
        self.pause()
        result=dict(status='waiting',gameplay_authorized=False,reason='live_members_pending')
        if identity.get('status')!='live_observations_matched' or expires<=self.clock():return result
        players=identity['players']
        if len(players)!=len(self.members) or {p['account'] for p in players}!=self.members:
            return dict(result,reason='binding_roster_mismatch')
        if set(offers)!=self.members-{self.account} or any(not isinstance(o,dict) or o.get('authority')!=self.authority for o in offers.values()):
            return dict(result,reason='fixed_authority_not_agreed')
        # A verified same-run load changes the latest boundary receipt, not
        # the expedition. Live identity still re-confirms that receipt before
        # advance(); keep its sequence out of the durable shared-run identity.
        members=[{k:v for k,v in p.items() if k!='boundary_sequence'} for p in players]
        basis=dict(players=sorted(copy.deepcopy(members),key=lambda p:p['account']),
            native_session=identity['native_session'],profile=self.profile,build=REVISION,protocol=2)
        last_key='team-binding-last:'+self.authority
        last=self.store.db.execute('SELECT body FROM meta WHERE key=?',(last_key,)).fetchone()
        if last:
            prior=json.loads(last[0]);runs={p['account']:p['local_run'] for p in prior['basis']['players']}
            changed=[p['local_run']!=runs.get(p['account']) for p in basis['players']]
            if any(changed) and not all(changed):
                return dict(result,reason='all_members_next_expedition_pending')
        key='team-binding-proposal:'+self.authority+':'+canonical(basis)
        saved=self.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
        proposal=json.loads(saved[0]) if saved else None
        if self.account==self.authority:
            if proposal is None:
                identifier=str(uuid.uuid4())
                proposal=dict(v=2,authority=self.authority,basis=basis,run='run:'+identifier,team='team:'+identifier,term=1)
        else:
            incoming=offers[self.authority].get('proposal')
            if not self._valid(incoming,basis):return dict(result,reason='current_authority_proposal_pending')
            if proposal is not None and proposal!=incoming:
                return dict(result,status='blocked',reason='authority_changed_proposal_for_existing_scope')
            proposal=incoming
        if not self._valid(proposal,basis):raise Rejected('stored_team_binding_invalid')
        if saved is None:self.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,canonical(proposal)))
        self.offer=dict(authority=self.authority,proposal=copy.deepcopy(proposal))
        if any(o.get('proposal')!=proposal for o in offers.values()):
            return dict(result,reason='member_confirmation_pending')
        self.accepted=copy.deepcopy(proposal);self.expires=expires
        self.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(last_key,canonical(proposal)))
        return dict(status='agreed',binding=copy.deepcopy(proposal),gameplay_authorized=False)
