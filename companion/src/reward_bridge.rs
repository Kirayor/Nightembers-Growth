//! Nightembers owns policy/persistence; NRMA owns these existing game callbacks.
//! All engine work runs on NRMA's local-player update, never on the IPC thread.
use std::{cell::Cell, collections::{BTreeMap, VecDeque}, ptr, sync::Mutex};
use crate::{read_ptr, read_i32};

pub const ABI:u32=1;
pub const BEGIN:u32=1;
pub const SPAWN:u32=2;
pub const SYNC:u32=3;
pub const CONSUME:u32=4;
pub const MOVE:u32=5;
pub const END:u32=6;
pub const GRANT_PASSIVE:u32=7;
pub const GRANT_EQUIPMENT:u32=8;
pub const GRANT_GOOD:u32=9;
pub const GRANT_RUNES:u32=10;
pub const GRANT_POTENTIAL:u32=11;
pub const KING_TARGET:u32=13;
pub const KING_UPGRADE:u32=14;
pub const PENDING:u32=0;
pub const APPLIED:u32=1;
pub const STALE:u32=3;
pub const FAILED:u32=5;
pub const PARTIAL:u32=6;
// A zero good means no option. Qualities are native display flags, not affixes.
#[repr(C)]
#[derive(Clone,Copy,Debug,Default,PartialEq)]
pub struct Request {
 pub abi:u32,pub kind:u32,pub scope:u64,pub ticket:u64,pub ball:u64,
 pub revision:u32,pub slot:u32,pub goods:[u32;3],pub tiers:[u32;3],
 pub refresh_mask:u32,pub map:u32,pub position:[f32;3],pub reserved:u32,
}
#[repr(C)]
#[derive(Clone,Copy,Debug,Default)]
pub struct Reply {pub abi:u32,pub status:u32,pub ticket:u64,pub ball:u64,pub revision:u32,pub handles:[u32;3]}
#[repr(C)]
#[derive(Clone,Copy,Debug,Default)]
pub struct Event {pub sequence:u64,pub scope:u64,pub ball:u64,pub kind:u32,pub slot:u32,pub revision:u32,pub good:u32,pub level:i32,pub reserved:u32}
#[derive(Clone,Debug)]
struct Ball {request:Request,handles:[u32;3],ready:bool,selected:Option<usize>,pending:u32,deferred_choice:Option<(usize,u32,i32)>,right:Option<crate::reward_king::Frozen>}
#[derive(Default)]
struct State {
 scope:u64,sequence:u64,queue:VecDeque<Request>,receipts:BTreeMap<(u64,u64),(Request,Reply)>,
 targets:BTreeMap<(u64,u64),crate::reward_king::Frozen>,balls:BTreeMap<u64,Ball>,events:Vec<Event>,retired:BTreeMap<u32,(u64,usize)>,levels:u32,
 passive_retry:BTreeMap<(u64,u64),u64>,
 gift_retry:BTreeMap<(u64,u64),(u64,u8)>,
}
impl State {
 fn submit(&mut self,r:Request)->u32 {
  if r.abi!=ABI||r.scope==0||r.ticket==0||r.reserved!=0||!(BEGIN..=KING_UPGRADE).contains(&r.kind)
   ||!r.position.iter().all(|v|v.is_finite()) {return FAILED;}
  if r.kind==KING_TARGET&&(r.goods!=[0;3]||r.slot!=0){return FAILED;}
  if r.kind==KING_UPGRADE&&(r.ball==0||r.revision!=0||r.slot!=0){return FAILED;}
  if r.kind==GRANT_PASSIVE && (r.ball!=0||!crate::reward_passives::valid(r.goods[0])||r.goods[1..]!=[0,0]){return FAILED;}
  if r.kind==GRANT_EQUIPMENT&&(r.ball!=0||r.revision!=0||r.slot!=0||(!crate::reward_gifts::valid(r.goods[0],r.goods[1],r.goods[2])||!crate::reward_gifts::valid_attachments(r.tiers))){return FAILED;}
  if matches!(r.kind,GRANT_GOOD..=GRANT_POTENTIAL){
   if r.ball!=0||r.revision!=0||r.slot!=0{return FAILED;}
   let valid=match r.kind{GRANT_GOOD=>r.goods==[crate::reward_instant::STONE_LOT,crate::reward_instant::STONE,1],GRANT_RUNES=>[6666,8888,22222,44444,66666].contains(&r.goods[0])&&r.goods[1..]==[0,0],GRANT_POTENTIAL=>crate::red_envelope::LOTS.contains(&(r.goods[0]as i32))&&r.goods[1..]==[0,0],_=>false};
   if !valid{return FAILED;}
  }
  if matches!(r.kind,SPAWN|SYNC) && (r.ball==0 || r.goods.iter().all(|&g|g==0)
   || r.goods.iter().enumerate().any(|(i,&g)|g!=0&&(g>=0x10000000||!(1..=3).contains(&r.tiers[i])))
   || (0..3).any(|i|(i+1..3).any(|j|r.goods[i]!=0&&r.goods[i]==r.goods[j]))||r.refresh_mask&!7!=0) {return FAILED;}
  if let Some((old,reply))=self.receipts.get(&(r.scope,r.ticket)) {return if old==&r {reply.status}else{FAILED};}
  if r.kind!=BEGIN&&r.scope!=self.scope {return STALE;}
  if r.kind==BEGIN&&self.scope!=0&&r.scope!=self.scope {return STALE;}
  let reply=Reply{abi:ABI,ticket:r.ticket,ball:r.ball,..Default::default()};
  self.receipts.insert((r.scope,r.ticket),(r,reply));if r.kind==END{self.queue.push_front(r);}else{self.queue.push_back(r);}PENDING
 }
 fn event(&mut self,ball:u64,kind:u32,slot:usize,level:i32) {
  let Some(b)=self.balls.get_mut(&ball)else{return;};
  if b.selected.is_some(){return;}
  if b.pending!=0{
   // Opening waits for the helper to reconcile ownership. The dialog
   // can confirm and close before that response arrives.
   if b.pending==1&&kind==3&&b.deferred_choice.is_none(){
    b.deferred_choice=Some((slot,b.request.goods[slot],level));
   }
   return;
  }
  if kind==3{let base=crate::BASE.load(std::sync::atomic::Ordering::Acquire);b.right=Some(unsafe{let world=if base!=0{read_ptr(base+crate::WORLD_RVA)}else{0};let actor=if world!=0{read_ptr(world+0x174e8)}else{0};if actor==0{crate::reward_king::Frozen::Skip}else{crate::reward_king::capture(actor,base)}});}
  b.ready=false;b.pending=kind;self.sequence+=1;
  self.events.push(Event{sequence:self.sequence,scope:self.scope,ball,kind,slot:slot as u32,
   revision:b.request.revision,good:b.request.goods.get(slot).copied().unwrap_or(0),level,reserved:0});
 }
 fn locate(&self,uid:u32)->Option<(u64,usize)> {
  if uid==0{return None;}
  self.balls.iter().find_map(|(&id,b)|b.handles.iter().position(|&h|h==uid).map(|i|(id,i)))
   .or_else(||self.retired.get(&uid).copied())
 }
 fn observe_level(&mut self,level:i32,discovery:Option<u32>) {
  if self.scope==0||!(2..=20).contains(&level)||self.levels&(1u32<<level)!=0{return;}
  self.levels|=1u32<<level;self.sequence+=1;
  // Only an actual sample is emitted. Skipped levels have no historical
  // discovery observation and must remain unresolved in the policy layer.
  self.events.push(Event{sequence:self.sequence,scope:self.scope,kind:if discovery.is_some(){5}else{4},
   good:discovery.unwrap_or(0),level,..Default::default()});
 }
}
static STATE:Mutex<State>=Mutex::new(State{scope:0,sequence:0,queue:VecDeque::new(),receipts:BTreeMap::new(),targets:BTreeMap::new(),balls:BTreeMap::new(),events:Vec::new(),retired:BTreeMap::new(),levels:0,passive_retry:BTreeMap::new(),gift_retry:BTreeMap::new()});
static SPAWN_TRACE:Mutex<Option<(u64,u64,i32,i32,u32)>>=Mutex::new(None);
fn spawn_trace(r:&Request,raw_slot:i32,owner_slot:i32,reason:u32){
 let value=(r.scope,r.ticket,raw_slot,owner_slot,reason);
 let changed=SPAWN_TRACE.lock().map(|mut previous|{let changed=*previous!=Some(value);*previous=Some(value);changed}).unwrap_or(false);
 if changed{crate::nlog_info!("Nightembers spawn scope={} ticket={} raw_slot={} owner_slot={} stage={}",r.scope,r.ticket,raw_slot,owner_slot,reason);}
}
pub fn current_scope()->u64{STATE.lock().map(|s|s.scope).unwrap_or(0)}

#[cfg(test)]
pub unsafe extern "system" fn NightembersRewardSubmit(r:*const Request)->u32 {
 if r.is_null(){return FAILED;}
 if (*r).kind==crate::reward_team::LEASE_KIND{return crate::reward_team::submit(&*r);}
 let request=ptr::read_unaligned(r);
 let (status,fresh)=STATE.lock().map(|mut s|{let fresh=!s.receipts.contains_key(&(request.scope,request.ticket));(s.submit(request),fresh)}).unwrap_or((FAILED,false));
 if status==PENDING&&fresh{crate::nlog_info!("Nightembers queued scope={} ticket={} kind={}",request.scope,request.ticket,request.kind);}
 status
}
#[cfg(test)]
pub unsafe extern "system" fn NightembersRewardPoll(scope:u64,ticket:u64,out:*mut Reply)->u32 {
 if !out.is_null()&&ticket==0{if let Some(s)=crate::reward_team::poll(scope){ptr::write_unaligned(out,s);return APPLIED;}return STALE;}
 if out.is_null(){return FAILED;}
 if let Some(reply)=crate::reward_diagnostics::poll(scope,ticket){ptr::write_unaligned(out,reply);return reply.status;}
 let Ok(s)=STATE.lock()else{return FAILED;};
 let Some((_,reply))=s.receipts.get(&(scope,ticket))else{return STALE;};
 ptr::write_unaligned(out,*reply);reply.status
}
#[cfg(test)]
pub unsafe extern "system" fn NightembersRewardEvent(scope:u64,after:u64,out:*mut Event)->u32 {
 if out.is_null(){return FAILED;}
 let Ok(s)=STATE.lock()else{return FAILED;};if s.scope!=scope{return STALE;}
 if let Some(e)=s.events.iter().find(|e|e.scope==scope&&e.sequence>after){ptr::write_unaligned(out,*e);APPLIED}else{PENDING}
}
#[derive(Clone,Copy,Default)]
struct SpawnScope {manager:usize,slot:u8,request:Request,nodes:[usize;3],attempted:u8}
thread_local!{static SPAWNING:Cell<SpawnScope>=Cell::new(SpawnScope::default());}

// Called before the original NRMA descriptor routing. Other drops are untouched.
pub unsafe fn create(manager:usize,d:usize,original:unsafe extern "system" fn(usize,usize)->usize)->Option<usize>{
 if let Some(result)=crate::reward_gifts::create(manager,d,original){return Some(result);}
 let scope=SPAWNING.with(Cell::get);
 if scope.manager==0||scope.manager!=manager||d==0||read_i32(d+0xb8)!=crate::hex_pool::TEMPLATE_LOT{return None;}
 let flags=ptr::read_unaligned((d+0x58)as*const u32);let owner=ptr::read_unaligned((d+0xaa)as*const u16);
 if flags&15!=2{return None;}
 if ((owner>>7)&3)as u8!=scope.slot{return Some(0);}
 let i=ptr::read((d+0xa9)as*const u8)as usize;
 if i>=3||scope.attempted&(1<<i)!=0||scope.request.goods[i]==0{return Some(0);}
 SPAWNING.with(|c|{let mut s=c.get();s.attempted|=1<<i;c.set(s);});
 let old=ptr::read_unaligned((d+8)as*const u32);
 ptr::write_unaligned((d+8)as*mut u32,0x40000000|scope.request.goods[i]);
 ptr::write_unaligned((d+0x58)as*mut u32,flags&!0x10);
 ptr::write_unaligned((d+0xaa)as*mut u16,(owner&!15)|scope.request.tiers[i]as u16);
 let node=original(manager,d);
 ptr::write_unaligned((d+8)as*mut u32,old);ptr::write_unaligned((d+0x58)as*mut u32,flags);ptr::write_unaligned((d+0xaa)as*mut u16,owner);
 SPAWNING.with(|c|{let mut s=c.get();s.nodes[i]=node;c.set(s);});Some(node)
}
pub unsafe fn group(incoming:usize,candidate:usize)->Option<u8>{
 // The upstream grouping callback also dereferences both nodes. Reject an
 // empty pair here rather than falling through to another null read.
 if incoming==0||candidate==0{return Some(0);}
 let scope=SPAWNING.with(Cell::get);
 if scope.manager!=0&&read_i32(incoming+0xd8)==crate::hex_pool::TEMPLATE_LOT {
  return Some((candidate!=0&&scope.nodes.contains(&candidate))as u8);
 }
 // Existing groups may be compared again outside creation. Isolation must
 // work in both argument orders, including after a world relocation.
 let a=ptr::read_unaligned((incoming+0x78)as*const u32);
 let b=ptr::read_unaligned((candidate+0x78)as*const u32);
 let Ok(s)=STATE.lock()else{return Some(0);};
 match (s.locate(a),s.locate(b)) {
  (Some((left,_)),Some((right,_)))=>Some((left==right)as u8),
  (Some(_),None)|(None,Some(_))=>Some(0),
  (None,None)=>None,
 }
}
unsafe fn node(base:usize,uid:u32)->usize {
 if uid==0{return 0;}
 let manager=read_ptr(base+crate::ITEMS_RVA);if manager==0{return 0;}
 let lookup:unsafe extern "system" fn(usize,u32)->usize=std::mem::transmute(base+crate::potential_fission::LOOKUP_RVA);
 lookup(manager,uid)
}
unsafe fn level(base:usize)->i32 {let game=read_ptr(base+crate::GAME_DATA_RVA);if game==0{return 0;}let data=read_ptr(game+8);if data==0{0}else{read_i32(data+0x68)}}
const DISCOVERY_RVA:usize=0x6c7e40;
unsafe fn discovery(player:usize,base:usize)->Option<u32> {
 if player==0||base==0{return None;}
 // Pinned native status getter, not the weapon-discovery category. Evidence:
 // reinforcement-flow/inspect_native_discovery.py. Native code owns the curve,
 // active effects, debug override, scaling and rounding.
 if std::slice::from_raw_parts((base+DISCOVERY_RVA)as*const u8,5)!=[0x48,0x89,0x5c,0x24,0x08]{return None;}
 let vtable=read_ptr(player);if vtable==0{return None;}
 let target=read_ptr(vtable+0x190);let Some(rva)=target.checked_sub(base)else{return None;};
 if !((0x1000..0x2bb4c00).contains(&rva)||(0x2bb5000..0x2bc1e00).contains(&rva)||(0x4a94000..0x7c5d600).contains(&rva)){return None;}
 let effects=read_ptr(player+0x190);if effects==0{return None;}
 let get_data:unsafe extern "system" fn(usize)->usize=std::mem::transmute(target);
 let data=get_data(player);if data==0{return None;}
 let get_discovery:unsafe extern "system" fn(usize,usize)->i32=std::mem::transmute(base+DISCOVERY_RVA);
 u32::try_from(get_discovery(data,effects)).ok()
}
pub unsafe fn pickup(manager:usize,uid:u32,base:usize)->bool {
 if manager!=read_ptr(base+crate::ITEMS_RVA){return false;}
 let Ok(mut s)=STATE.lock()else{return false;};let Some((id,i))=s.locate(uid)else{return false;};
 let b=&s.balls[&id];
 if (b.ready||b.pending==1)&&b.handles[i]==uid&&b.request.goods[i]!=0{s.event(id,3,i,level(base));}
 true // No native grant yet. SQLite commits the selected stage before removal.
}

// No game pointers survive an engine callback; only native handles are retained.
pub(crate) unsafe fn observe_current_level(player:usize,base:usize){
 if player!=0&&base!=0 {let current=level(base);
  let fresh=STATE.lock().is_ok_and(|s|s.scope!=0&&(2..=20).contains(&current)&&s.levels&(1u32<<current)==0);
  if fresh {let observed=discovery(player,base);if let Ok(mut s)=STATE.lock(){s.observe_level(current,observed);}}
 }
}
pub unsafe fn update(player:usize,base:usize){
 observe_current_level(player,base);
 let request=STATE.lock().ok().and_then(|mut s|s.queue.pop_front());let Some(r)=request else{return;};
 let mut reply=Reply{abi:ABI,status:APPLIED,ticket:r.ticket,ball:r.ball,revision:r.revision,handles:[0;3]};
 if r.kind==BEGIN {
  if let Ok(mut s)=STATE.lock(){if s.scope!=0&&s.scope!=r.scope{reply.status=STALE;}else{if s.scope==0{s.levels=0;}s.scope=r.scope;}}
 }else if !STATE.lock().is_ok_and(|s|s.scope==r.scope){reply.status=STALE;}
 else if r.kind==SPAWN {
  let prior=STATE.lock().ok().and_then(|s|s.balls.get(&r.ball).cloned());
  if let Some(b)=prior {reply.handles=b.handles;reply.status=if b.request.goods==r.goods{APPLIED}else{STALE};}
  else {
   let manager=read_ptr(base+crate::ITEMS_RVA);let game=read_ptr(base+crate::GAME_DATA_RVA);
    let data=if game!=0{read_ptr(game+8)}else{0};let raw=if data!=0{read_i32(data+8)}else{0};
    // Source local personal rewards map the valid native zero slot to owner 1.
    let slot=if data!=0{raw.max(1)}else{0};
   if manager==0||!(1..=3).contains(&slot)||SPAWNING.with(|c|c.get().manager!=0){
     spawn_trace(&r,raw,slot,if manager==0{1}else if data==0{2}else if !(1..=3).contains(&slot){3}else{4});
    if let Ok(mut s)=STATE.lock(){s.queue.push_front(r);}return;
   }
    spawn_trace(&r,raw,slot,5);
   SPAWNING.with(|c|c.set(SpawnScope{manager,slot:slot as u8,request:r,..Default::default()}));
   let spawn:unsafe extern "system" fn(usize,usize,i32,u8,u8,u8,u8,*const f32)->u8=std::mem::transmute(base+crate::SPAWN_RVA);
   let native_result=spawn(manager,player,crate::hex_pool::TEMPLATE_LOT,0,1,1,0,[0f32;4].as_ptr());
   let scope=SPAWNING.with(|c|c.replace(SpawnScope::default()));
   reply.handles=scope.nodes.map(|n|if n==0{0}else{ptr::read_unaligned((n+0x78)as*const u32)});
   crate::nlog_info!("Nightembers spawn result scope={} ticket={} native_return={} attempted_mask={} handles={:?}",r.scope,r.ticket,native_result,scope.attempted,reply.handles);
   for node in scope.nodes.into_iter().filter(|&node|node!=0){
    crate::nlog_info!("Nightembers spawn node ticket={} uid={} map={:x} position={:?}",r.ticket,ptr::read_unaligned((node+0x78)as*const u32),ptr::read_unaligned((node+0x94)as*const u32),ptr::read_unaligned((node+0x98)as*const [f32;3]));
   }
   if (0..3).any(|i|(r.goods[i]!=0)!=(reply.handles[i]!=0)){reply.status=PARTIAL;}
    spawn_trace(&r,raw,slot,if reply.status==APPLIED{6}else{7});
   if let Ok(mut s)=STATE.lock(){s.balls.insert(r.ball,Ball{request:r,handles:reply.handles,ready:false,pending:0,deferred_choice:None,selected:None,right:None});}
  }
 }else if r.kind==KING_TARGET {
  let frozen=if r.ball==0{None}else{STATE.lock().ok().and_then(|s|s.targets.get(&(r.scope,r.ball)).cloned().or_else(||s.balls.get(&r.ball).filter(|b|b.request.revision==r.revision).and_then(|b|b.right.clone())))};
  if let Some(frozen)=frozen{reply.handles=crate::reward_king::values(&frozen);if let Ok(mut s)=STATE.lock(){s.targets.insert((r.scope,r.ticket),frozen);}}else{reply.status=STALE;}
 }else if r.kind==KING_UPGRADE {
  let frozen=STATE.lock().ok().and_then(|s|s.targets.get(&(r.scope,r.ball)).cloned());
  if let Some(mut frozen)=frozen{
   if crate::reward_king::values(&frozen)!=r.goods{reply.status=FAILED;}else{reply.handles=r.goods;reply.status=crate::reward_king::apply(player,base,&mut frozen);}
   if let Ok(mut s)=STATE.lock(){s.targets.insert((r.scope,r.ball),frozen);if reply.status==PENDING{s.queue.push_front(r);}}
   if reply.status==PENDING{return;}
  }else{reply.status=STALE;}
 }else if r.kind==GRANT_PASSIVE {
  let now=crate::GetTickCount64();
  if STATE.lock().is_ok_and(|s|s.passive_retry.get(&(r.scope,r.ticket)).is_some_and(|next|now<*next)){
   if let Ok(mut s)=STATE.lock(){s.queue.push_back(r);}return;
  }
  // Native attachment/its owner controller can become visible after apply.
  // Keep this exact ticket pending until grant confirms both, never seal a
  // transient missing readback as FAILED or hold unrelated work behind it.
  if !crate::reward_passives::grant(player,base,r.goods[0]){
   if let Ok(mut s)=STATE.lock(){s.passive_retry.insert((r.scope,r.ticket),now.saturating_add(250));s.queue.push_back(r);}return;
  }
  if let Ok(mut s)=STATE.lock(){s.passive_retry.remove(&(r.scope,r.ticket));}
  if r.goods[0]==8847200{let frozen=crate::reward_king::capture(player,base);if let Ok(mut s)=STATE.lock(){s.targets.insert((r.scope,r.ticket),frozen);}}
 }else if r.kind==GRANT_EQUIPMENT {
  let key=(r.scope,r.ticket);
  let now=crate::GetTickCount64();
  let (next,attempts)=STATE.lock().ok().and_then(|s|s.gift_retry.get(&key).copied()).unwrap_or((0,0));
  if now<next{
   if let Ok(mut s)=STATE.lock(){s.queue.push_back(r);}return;
  }
  if !crate::reward_gifts::ready(player,base)||crate::CALLBACK_LOCK.swap(true,std::sync::atomic::Ordering::AcqRel){
   if let Ok(mut s)=STATE.lock(){s.gift_retry.insert(key,(now.saturating_add(1000),attempts));s.queue.push_back(r);}return;
  }
  let (status,handles)=crate::reward_gifts::spawn(player,base,r.goods[0],r.goods[1],r.goods[2],r.tiers);
  crate::CALLBACK_LOCK.store(false,std::sync::atomic::Ordering::Release);
  reply.status=status;reply.handles=handles;
  if status==PENDING{
   if attempts<2{
    if let Ok(mut s)=STATE.lock(){s.gift_retry.insert(key,(now.saturating_add(1000),attempts+1));s.queue.push_back(r);}return;
   }
   // No matching descriptor was captured in three synchronous attempts.
   // End this ticket without recreating it every game update.
   reply.status=FAILED;
   crate::nlog_info!("Nightembers gift no matching descriptor ticket={} lot={} weapon={} custom={}",r.ticket,r.goods[0],r.goods[1],r.goods[2]);
  }
  if let Ok(mut s)=STATE.lock(){s.gift_retry.remove(&key);}
 }else if matches!(r.kind,GRANT_GOOD..=GRANT_POTENTIAL){
  if !crate::reward_instant::ready(player,base)||crate::CALLBACK_LOCK.swap(true,std::sync::atomic::Ordering::AcqRel){if let Ok(mut s)=STATE.lock(){s.queue.push_front(r);}return;}
  let(status,handles)=match r.kind{GRANT_GOOD=>crate::reward_instant::stones(player,base),GRANT_RUNES=>crate::reward_instant::runes(player,base,r.goods[0]),_=>crate::reward_instant::potential(player,base,r.goods[0]as i32)};
  crate::CALLBACK_LOCK.store(false,std::sync::atomic::Ordering::Release);reply.status=status;reply.handles=handles;
  if status==PENDING{if let Ok(mut s)=STATE.lock(){s.queue.push_front(r);}return;}
 }else if r.kind==END {
  // Preserve receipts and monotonically increasing event numbers for reconciliation.
  let balls=STATE.lock().map(|s|s.balls.values().cloned().collect::<Vec<_>>()).unwrap_or_default();
  for b in balls {if !remove(base,b.handles){reply.status=PARTIAL;}}
  if !crate::reward_passives::clear(player,base){reply.status=PARTIAL;}
  if reply.status==APPLIED {if let Ok(mut s)=STATE.lock(){
   s.scope=0;s.levels=0;s.balls.clear();s.targets.clear();s.retired.clear();s.passive_retry.clear();s.gift_retry.clear();
   // END must retire unpublished work instead of waiting behind a failed
   // ground projection forever or carrying that award into the next run.
   let canceled=s.queue.iter().filter(|q|q.scope==r.scope).map(|q|(q.scope,q.ticket)).collect::<Vec<_>>();
   s.queue.retain(|q|q.scope!=r.scope);
   for key in canceled{if let Some((_,reply))=s.receipts.get_mut(&key){if reply.status==PENDING{reply.status=STALE;}}}
  }}
 }else {
  let prior=STATE.lock().ok().and_then(|s|s.balls.get(&r.ball).cloned());
  if let Some(mut b)=prior {
   reply.handles=b.handles;
   let mut choice=None;
   if r.kind==SYNC {
    if b.selected.is_some()||r.revision<b.request.revision||r.refresh_mask&b.request.refresh_mask!=b.request.refresh_mask
     {reply.status=STALE;}
    else {
     let nodes=b.handles.map(|u|node(base,u));
     if (0..3).any(|i|b.request.goods[i]!=0&&(nodes[i]==0||read_i32(nodes[i]+0xd8)!=crate::hex_pool::TEMPLATE_LOT
      ||ptr::read_unaligned((nodes[i]+0x28)as*const u32)!=(0x40000000|b.request.goods[i]))){reply.status=STALE;}
     else {
      // 57D400 enumerates group UIDs and invokes this exact single-node
      // removal routine; it unlinks both choice neighbors before freeing.
      let remove_one:unsafe extern "system" fn(usize,u32)->u8=std::mem::transmute(base+0x580f70);
      {
       let live=b.handles.map(|h|node(base,h));
       if (0..3).any(|i|r.goods[i]!=0&&live[i]==0) {
        let anchor=live.into_iter().find(|&n|n!=0).unwrap_or(0);
        let manager=read_ptr(base+crate::ITEMS_RVA);let game=read_ptr(base+crate::GAME_DATA_RVA);
         let data=if game!=0{read_ptr(game+8)}else{0};let slot=if data!=0{read_i32(data+8).max(1)}else{0};
        if anchor==0||!(1..=3).contains(&slot){reply.status=PARTIAL;}
        else {
         let map=ptr::read_unaligned((anchor+0x94)as*const u32);
         let pos=ptr::read_unaligned((anchor+0x98)as*const [f32;3]);
         let attempted=(0..3).fold(0,|mask,i|mask|if live[i]!=0{1<<i}else{0});
         SPAWNING.with(|c|c.set(SpawnScope{manager,slot:slot as u8,request:r,nodes:live,attempted}));
         let spawn:unsafe extern "system" fn(usize,usize,i32,u8,u8,u8,u8,*const f32)->u8=std::mem::transmute(base+crate::SPAWN_RVA);
         spawn(manager,player,crate::hex_pool::TEMPLATE_LOT,0,1,1,0,[0f32;4].as_ptr());
         let created=SPAWNING.with(|c|c.replace(SpawnScope::default())).nodes;
         for i in 0..3{if live[i]==0&&created[i]!=0 {
          crate::reward_recovery::set_location(created[i],map,pos);
          if b.handles[i]!=0 {if let Ok(mut s)=STATE.lock(){s.retired.insert(b.handles[i],(r.ball,i));}}
          b.handles[i]=ptr::read_unaligned((created[i]+0x78)as*const u32);
         }}
         if (0..3).any(|i|r.goods[i]!=0&&created[i]==0){reply.status=PARTIAL;}
        }
       }
       if reply.status==APPLIED {
        for i in 0..3 {if r.goods[i]==0&&node(base,b.handles[i])!=0 {remove_one(read_ptr(base+crate::ITEMS_RVA),b.handles[i]);}}
        if (0..3).any(|i|r.goods[i]==0&&node(base,b.handles[i])!=0){reply.status=PARTIAL;}
       }
       let nodes=b.handles.map(|h|node(base,h));
       for i in 0..3{if nodes[i]!=0&&r.goods[i]!=0 {ptr::write_unaligned((nodes[i]+0x28)as*mut u32,0x40000000|r.goods[i]);
      let f=ptr::read_unaligned((nodes[i]+0xca)as*const u16);ptr::write_unaligned((nodes[i]+0xca)as*mut u16,(f&!15)|r.tiers[i]as u16);}}
      reply.handles=b.handles;
      if reply.status==APPLIED {
       choice=b.deferred_choice.take().filter(|&(slot,good,_)|r.goods[slot]==good);
       b.request=r;b.ready=true;b.pending=0;
      }else{b.ready=false;}
      }
     }
    }
   }else if r.kind==CONSUME {
    let i=r.slot as usize;
    if i>=3||b.request.revision!=r.revision||b.request.goods[i]==0||b.selected.is_some_and(|old|old!=i){reply.status=STALE;}
    else if remove(base,b.handles){b.selected=Some(i);b.ready=false;b.pending=0;}else{reply.status=PARTIAL;}
   }else if r.kind==MOVE {
    if b.selected.is_some(){reply.status=STALE;}else{for (i,uid) in b.handles.into_iter().enumerate(){if b.request.goods[i]==0{continue;}let n=node(base,uid);if n!=0{crate::reward_recovery::set_location(n,r.map,r.position);}else if uid!=0{reply.status=PARTIAL;}}}
   }
   if let Ok(mut s)=STATE.lock(){
    s.balls.insert(r.ball,b);
    if let Some((slot,_,level))=choice{s.event(r.ball,3,slot,level);}
   }
  }else{reply.status=STALE;}
 }
 if let Ok(mut s)=STATE.lock(){if let Some(entry)=s.receipts.get_mut(&(r.scope,r.ticket)){entry.1=reply;}}
}
unsafe fn remove(base:usize,handles:[u32;3])->bool {
 let manager=read_ptr(base+crate::ITEMS_RVA);if manager==0{return false;}
 let remove:unsafe extern "system" fn(usize,u32,u8)->u8=std::mem::transmute(base+crate::potential_fission::REMOVE_GROUP_RVA);
 for uid in handles {let n=node(base,uid);if n!=0{if read_i32(n+0xd8)!=crate::hex_pool::TEMPLATE_LOT{return false;}remove(manager,uid,0);}}
 handles.into_iter().all(|uid|node(base,uid)==0)
}

// The existing native menu callbacks supply live dialog pointers. Never poll a
// remembered pointer from the update loop after its dialog may have been freed.
unsafe fn rows(dialog:usize,base:usize)->Option<(usize,usize,u64)> {
 if dialog==0||read_ptr(dialog)!=base+0x2c5b020{return None;}
 let list=dialog+0x1770;if read_ptr(list)!=base+0x2c5afe8{return None;}
 let count=read_ptr(list+0x358);if !(1..=3).contains(&count){return None;}
 let first=(list+15)&!7;let s=STATE.lock().ok()?;let mut ball=None;
 for i in 0..count {
  let uid=ptr::read_unaligned((first+i*0x118+8)as*const u32);let (id,_)=s.locate(uid)?;
  if ball.is_some_and(|old|old!=id){return None;}ball=Some(id);
 }
 Some((first,count,ball?))
}
pub unsafe fn is_dialog(dialog:usize,base:usize)->bool {rows(dialog,base).is_some()}
pub unsafe fn opened(dialog:usize,base:usize) {
 if let Some((_,_,id))=rows(dialog,base){if let Ok(mut s)=STATE.lock(){s.event(id,1,0,level(base));}}
}
unsafe fn selected(dialog:usize,base:usize)->Option<(u64,usize)> {
 let (first,count,id)=rows(dialog,base)?;
 let select:unsafe extern "system" fn(usize)->usize=std::mem::transmute(base+crate::reward_reroll::SELECT_RVA);
 let row=select(dialog);if row<first||(row-first)%0x118!=0||(row-first)/0x118>=count{return None;}
 let uid=ptr::read_unaligned((row+8)as*const u32);let s=STATE.lock().ok()?;
 s.locate(uid).filter(|&(b,i)|b==id&&s.balls[&b].handles[i]==uid&&s.balls[&b].request.goods[i]!=0)
}
pub unsafe fn enabled(dialog:usize,base:usize)->Option<u8> {
 let (first,mut count,id)=rows(dialog,base)?;
 let b=STATE.lock().ok()?.balls.get(&id)?.clone();
 let mut changed=false;
 if b.ready {
  let retained:Vec<usize>=(0..count).filter(|&i|{
   let uid=ptr::read_unaligned((first+i*0x118+8)as*const u32);
   b.handles.iter().position(|&h|h==uid).is_some_and(|slot|b.request.goods[slot]!=0)
  }).collect();
  // Zero-option lifetime is deliberately not accepted by SYNC.
  if retained.len()!=count {
   let copy:unsafe extern "system" fn(usize,usize)->usize=std::mem::transmute(base+crate::reward_reroll::ITEM_COPY_RVA);
   let destroy:unsafe extern "system" fn(usize)=std::mem::transmute(base+crate::reward_reroll::ROW_DTOR_RVA);
   for (dest,&src) in retained.iter().enumerate(){if dest!=src {
    copy(first+dest*0x118+0x10,first+src*0x118+0x10);
    ptr::write_unaligned((first+dest*0x118+8)as*mut u32,ptr::read_unaligned((first+src*0x118+8)as*const u32));
   }}
   for i in retained.len()..count{destroy(first+i*0x118);}
   count=retained.len();ptr::write_unaligned((dialog+0x1770+0x358)as*mut usize,count);changed=true;
  }
  // Refilled slots are native MenuGaitem constructions, not shallow copies of
  // cached string/texture ownership. Existing visible row order may stay put;
  // original refresh slot is resolved by UID, never the compacted row index.
  for slot in 0..3 {
   let uid=b.handles[slot];
   if b.request.goods[slot]==0||(0..count).any(|i|ptr::read_unaligned((first+i*0x118+8)as*const u32)==uid){continue;}
   if count>=3{return Some(0);}
   let row=first+count*0x118;
   ptr::write_bytes(row as*mut u8,0,0x118);ptr::write(row as*mut usize,base+0x2c5af90);ptr::write((row+8)as*mut u32,uid);
   let ctor:unsafe extern "system" fn(usize,u32)=std::mem::transmute(base+crate::reward_reroll::ITEM_CTOR_RVA);
   ctor(row+0x10,uid);count+=1;ptr::write_unaligned((dialog+0x1770+0x358)as*mut usize,count);changed=true;
  }
 }
 if b.ready {for i in 0..count {changed|=refresh_row(first+i*0x118,base);}}
 if changed {
  let select:unsafe extern "system" fn(usize)->usize=std::mem::transmute(base+crate::reward_reroll::SELECT_RVA);
  let row=select(dialog);let i=if row>=first&&(row-first)/0x118<count{(row-first)/0x118}else{0};
  let bind:unsafe extern "system" fn(usize,usize,i32,u8)=std::mem::transmute(base+crate::reward_reroll::BIND_RVA);
  bind(dialog+0xe20,dialog+0x1770,i as i32,0);
 }
 let (_,slot)=selected(dialog,base)?;
 Some((b.ready&&b.selected.is_none()&&b.request.refresh_mask&(1<<slot)==0)as u8)
}
pub unsafe fn press(dialog:usize,base:usize)->bool {
 let Some((id,i))=selected(dialog,base)else{return false;};
 if let Ok(mut s)=STATE.lock(){if s.balls[&id].ready&&s.balls[&id].request.refresh_mask&(1<<i)==0{s.event(id,2,i,level(base));}}
 true
}
unsafe fn refresh_row(row:usize,base:usize)->bool {
 let uid=ptr::read_unaligned((row+8)as*const u32);let n=node(base,uid);if n==0{return false;}
 let good=ptr::read_unaligned((n+0x28)as*const u32);if ptr::read_unaligned((row+0x64)as*const u32)==good{return false;}
 #[repr(C,align(16))]struct Row([u8;0x118]);let mut tmp=Row([0;0x118]);let p=tmp.0.as_mut_ptr()as usize;
 ptr::write(p as*mut usize,base+0x2c5af90);ptr::write((p+8)as*mut u32,uid);
 let ctor:unsafe extern "system" fn(usize,u32)=std::mem::transmute(base+crate::reward_reroll::ITEM_CTOR_RVA);
 let copy:unsafe extern "system" fn(usize,usize)->usize=std::mem::transmute(base+crate::reward_reroll::ITEM_COPY_RVA);
 let destroy:unsafe extern "system" fn(usize)=std::mem::transmute(base+crate::reward_reroll::ROW_DTOR_RVA);
 ctor(p+0x10,uid);let changed=ptr::read_unaligned((p+0x64)as*const u32)==good;
 if changed{copy(row+0x10,p+0x10);}destroy(p);changed
}

#[cfg(test)]mod passive_receipt_tests{use super::*;
 #[test]fn delayed_attachment_keeps_ticket_pending_other_rewards_progress_and_end_cancels(){unsafe{
  use crate::win::*;use std::collections::BTreeSet;
  #[derive(Default)]struct Sim{visible:BTreeSet<i32>,queued:BTreeSet<i32>,calls:BTreeMap<i32,u32>}
  unsafe extern "system" fn has(manager:usize,id:i32)->u8{(&*(manager as*const Sim)).visible.contains(&id)as u8}
  unsafe extern "system" fn apply(actor:usize,id:i32,_:u8)->u8{
   let s=&mut*(read_ptr(actor+0x190)as*mut Sim);*s.calls.entry(id).or_default()+=1;
   if id==99045001{s.visible.insert(id);}else{s.queued.insert(id);}1
  }
  unsafe extern "system" fn remove(manager:usize,id:i32)->u8{(&mut*(manager as*mut Sim)).visible.remove(&id)as u8}
  let memory=VirtualAlloc(ptr::null_mut(),0x4000000,MEM_COMMIT|MEM_RESERVE,PAGE_EXECUTE_READWRITE);assert!(!memory.is_null());let base=memory as usize;
  for(rva,fun)in[(crate::HAS_EFFECT_RVA,has as*const()as usize),(crate::APPLY_SELF_RVA,apply as*const()as usize),(crate::REMOVE_EFFECT_RVA,remove as*const()as usize)]{
   let mut code=vec![0x48,0xb8];code.extend(fun.to_le_bytes());code.extend([0xff,0xe0]);ptr::copy_nonoverlapping(code.as_ptr(),(base+rva)as*mut u8,code.len());
  }
  let mut sim=Sim::default();let mut actor=vec![0usize;256];actor[0x190/8]=&mut sim as*mut Sim as usize;let player=actor.as_ptr()as usize;
  *STATE.lock().unwrap()=State::default();
  let begin=Request{abi:ABI,kind:BEGIN,scope:79,ticket:1,..Default::default()};assert_eq!(NightembersRewardSubmit(&begin),PENDING);update(player,base);
  let first=Request{kind:GRANT_PASSIVE,ticket:2,goods:[99045000,0,0],..begin};let other=Request{ticket:3,goods:[99045001,0,0],..first};
  assert_eq!(NightembersRewardSubmit(&first),PENDING);assert_eq!(NightembersRewardSubmit(&other),PENDING);
  update(player,base);let mut reply=Reply::default();assert_eq!(NightembersRewardPoll(79,2,&mut reply),PENDING);
  assert_eq!(NightembersRewardSubmit(&first),PENDING);assert_eq!(STATE.lock().unwrap().queue.len(),2);
  update(player,base);assert_eq!(NightembersRewardPoll(79,3,&mut reply),APPLIED);
  update(player,base);assert_eq!(sim.calls[&99045000],1); // throttled, no repeated immediate apply
  sim.visible.insert(99045000);sim.queued.clear();STATE.lock().unwrap().passive_retry.clear();
  update(player,base);assert_eq!(NightembersRewardPoll(79,2,&mut reply),APPLIED);assert_eq!(sim.calls[&99045000],1);
  assert_eq!(NightembersRewardSubmit(&first),APPLIED);assert!(STATE.lock().unwrap().queue.is_empty());
  let waiting=Request{ticket:4,goods:[99045002,0,0],..first};NightembersRewardSubmit(&waiting);update(player,base);
  assert_eq!(NightembersRewardPoll(79,4,&mut reply),PENDING);
  sim.visible.insert(99045002); // the deferred effect arrives just before END
  let end=Request{kind:END,ticket:5,..begin};NightembersRewardSubmit(&end);update(player,base);
  assert_eq!(NightembersRewardPoll(79,5,&mut reply),APPLIED);assert_eq!(NightembersRewardPoll(79,4,&mut reply),STALE);
  assert!(STATE.lock().unwrap().passive_retry.is_empty());assert!(!sim.visible.contains(&99045000));assert!(!sim.visible.contains(&99045002));
  *STATE.lock().unwrap()=State::default();assert_ne!(VirtualFree(memory,0,MEM_RELEASE),0);
 }}
}
#[cfg(test)]mod tests {
 use super::*;
 #[test]fn missing_gift_descriptor_is_rate_limited_and_does_not_block_the_queue(){unsafe{
  use crate::win::*;
  use std::sync::atomic::{AtomicU32,Ordering};
  static CALLS:AtomicU32=AtomicU32::new(0);
  unsafe extern "system" fn spawn(_:usize,_:usize,_:i32,_:u8,_:u8,_:u8,_:u8,_:*const f32)->u8{
   CALLS.fetch_add(1,Ordering::Relaxed);0
  }
  let mem=VirtualAlloc(ptr::null_mut(),0x4000000,MEM_COMMIT|MEM_RESERVE,PAGE_EXECUTE_READWRITE);
  assert!(!mem.is_null());let base=mem as usize;
  let mut code=vec![0x48,0xb8];code.extend((spawn as*const()as usize).to_le_bytes());code.extend([0xff,0xe0]);
  ptr::copy_nonoverlapping(code.as_ptr(),(base+crate::SPAWN_RVA)as*mut u8,code.len());
  let mut actor=[0usize;64];let mut modules=[0usize;16];modules[0x68/8]=1;
  actor[0x60/8]=1;actor[0x1b8/8]=modules.as_ptr()as usize;let player=actor.as_ptr()as usize;
  let data=[0usize;16];let game=[0usize,data.as_ptr()as usize];
  ptr::write((base+crate::GAME_DATA_RVA)as*mut usize,game.as_ptr()as usize);
  ptr::write((base+crate::ITEMS_RVA)as*mut usize,1);
  let begin=Request{abi:ABI,kind:BEGIN,scope:314,ticket:1,..Default::default()};
  let gift=Request{kind:GRANT_EQUIPMENT,ticket:2,goods:crate::reward_gifts::test_offer(),..begin};
  let other=Request{ticket:3,..begin};let mut reply=Reply::default();
  *STATE.lock().unwrap()=State::default();
  NightembersRewardSubmit(&begin);update(player,base);
  assert_eq!(NightembersRewardSubmit(&gift),PENDING);NightembersRewardSubmit(&other);
  update(player,base);assert_eq!(CALLS.load(Ordering::Relaxed),1);
  update(player,base);assert_eq!(NightembersRewardPoll(314,3,&mut reply),APPLIED);
  update(player,base);assert_eq!(CALLS.load(Ordering::Relaxed),1);
  for _ in 0..2{STATE.lock().unwrap().gift_retry.get_mut(&(314,2)).unwrap().0=0;update(player,base);}
  assert_eq!(NightembersRewardPoll(314,2,&mut reply),FAILED);
  assert_eq!(NightembersRewardSubmit(&gift),FAILED);
  update(player,base);assert_eq!(CALLS.load(Ordering::Relaxed),3);
  *STATE.lock().unwrap()=State::default();assert_ne!(VirtualFree(mem,0,MEM_RELEASE),0);
 }}
 #[test]fn equipment_uses_the_existing_ticket_receipt_and_never_requeues_partial_or_applied(){
  let mut s=State{scope:7,..Default::default()};
  let r=Request{abi:ABI,kind:GRANT_EQUIPMENT,scope:7,ticket:500,goods:crate::reward_gifts::test_offer(),..Default::default()};
  assert_eq!(s.submit(r),PENDING);assert_eq!(s.submit(r),PENDING);assert_eq!(s.queue.len(),1);s.queue.clear();
  for status in [APPLIED,PARTIAL]{s.receipts.get_mut(&(7,500)).unwrap().1.status=status;assert_eq!(s.submit(r),status);assert!(s.queue.is_empty());}
  let mut changed=r;changed.goods[2]+=1;assert_eq!(s.submit(changed),FAILED);assert!(s.queue.is_empty());
  for(kind,goods)in[(GRANT_GOOD,[99043100,10101,1]),(GRANT_RUNES,[6666,0,0]),(GRANT_POTENTIAL,[6100000,0,0])]{
   let r=Request{abi:ABI,kind,scope:7,ticket:500+u64::from(kind),goods,..Default::default()};
   assert_eq!(s.submit(r),PENDING);assert_eq!(s.submit(r),PENDING);assert_eq!(s.queue.len(),1);s.queue.clear();
   for status in[APPLIED,PARTIAL]{s.receipts.get_mut(&(7,r.ticket)).unwrap().1.status=status;assert_eq!(s.submit(r),status);assert!(s.queue.is_empty());}
  }
 }
 fn request(kind:u32,ticket:u64)->Request{Request{abi:ABI,kind,scope:7,ticket,ball:2,goods:[100,101,102],tiers:[1,2,3],..Default::default()}}
 #[test]fn abi_and_retry_are_stable(){
  assert_eq!(std::mem::size_of::<Request>(),88);assert_eq!(std::mem::size_of::<Reply>(),40);assert_eq!(std::mem::size_of::<Event>(),48);
  let mut s=State::default();let r=request(BEGIN,1);assert_eq!(s.submit(r),PENDING);assert_eq!(s.submit(r),PENDING);assert_eq!(s.queue.len(),1);
  let mut changed=r;changed.ball=3;assert_eq!(s.submit(changed),FAILED);assert_eq!(s.submit(request(SPAWN,2)),STALE);
 }
 #[test]fn two_balls_have_independent_pending_events_and_masks(){
  let mut s=State{scope:7,..Default::default()};
  for id in [2,3]{let mut r=request(SPAWN,id);r.ball=id;s.balls.insert(id,Ball{request:r,handles:[id as u32*10,0,0],ready:true,selected:None,pending:0,deferred_choice:None,right:None});}
  s.event(2,2,0,5);s.event(2,2,0,5);s.event(3,3,0,5);
  assert_eq!(s.events.len(),2);assert_eq!(s.locate(20),Some((2,0)));assert_eq!(s.locate(0),None);
  assert_eq!(s.events[0].kind,2);assert_eq!(s.events[1].kind,3);
 }
 #[test]fn confirmation_during_open_keeps_the_first_choice(){
  let mut state=State{scope:7,..Default::default()};
  let mut r=request(SPAWN,1);r.goods=[101,102,103];
  state.balls.insert(3,Ball{request:r,handles:[1,2,3],ready:true,selected:None,pending:0,deferred_choice:None,right:None});
  state.event(3,1,0,5);
  state.event(3,3,1,5);
  state.event(3,3,2,5);
  assert_eq!(state.events.len(),1);
  assert_eq!(state.balls[&3].deferred_choice,Some((1,102,5)));
 }
 #[test]fn zero_slots_and_duplicate_goods_are_not_filled(){
  let mut s=State{scope:7,..Default::default()};let mut r=request(SPAWN,3);r.goods=[100,0,0];assert_eq!(s.submit(r),PENDING);
  r.ticket=4;r.goods=[100,100,0];assert_eq!(s.submit(r),FAILED);
 }
 #[test]fn native_routing_preserves_descriptors_and_excludes_other_balls(){unsafe{
  use std::sync::atomic::{AtomicUsize,Ordering};
  static COUNT:AtomicUsize=AtomicUsize::new(0);
  unsafe extern "system" fn original(manager:usize,d:usize)->usize{
   assert_eq!(manager,123);assert_eq!(ptr::read_unaligned((d+0x58)as*const u32),2);
   assert_eq!((ptr::read_unaligned((d+0xaa)as*const u16)>>7)&3,1);
   assert_eq!(ptr::read_unaligned((d+8)as*const u32),0x40000000|100);
   COUNT.fetch_add(1,Ordering::Relaxed);0x1234
  }
  let mut descriptor=[0u64;32];let d=descriptor.as_mut_ptr()as usize;
  ptr::write_unaligned((d+0xb8)as*mut i32,crate::hex_pool::TEMPLATE_LOT);
  ptr::write_unaligned((d+0x58)as*mut u32,0x12);ptr::write_unaligned((d+0xaa)as*mut u16,0x40|0x80|3);
  ptr::write_unaligned((d+8)as*mut u32,0x40000000|99);
  let mut r=request(SPAWN,2);r.goods=[100,0,0];
  SPAWNING.with(|c|c.set(SpawnScope{manager:123,slot:1,request:r,..Default::default()}));
  assert_eq!(create(123,d,original),Some(0x1234));
  assert_eq!(ptr::read_unaligned((d+0x58)as*const u32),0x12);
  assert_eq!(ptr::read_unaligned((d+8)as*const u32),0x40000000|99);
  assert_eq!(ptr::read_unaligned((d+0xaa)as*const u16),0xc3);
  assert_eq!(create(123,d,original),Some(0)); // duplicate native descriptor
  ptr::write((d+0xa9)as*mut u8,1);assert_eq!(create(123,d,original),Some(0)); // short pool
  ptr::write_unaligned((d+0xaa)as*mut u16,0x40|0x100|3);assert_eq!(create(123,d,original),Some(0));
  let mut incoming=[0u64;32];let n=incoming.as_mut_ptr()as usize;
  ptr::write_unaligned((n+0xd8)as*mut i32,crate::hex_pool::TEMPLATE_LOT);
  assert_eq!(group(n,0x1234),Some(1));assert_eq!(group(n,0x5678),Some(0));
  assert_eq!(group(n,0),Some(0));assert_eq!(group(0,0x1234),Some(0));
  SPAWNING.with(|c|c.set(SpawnScope::default()));assert_eq!(COUNT.load(Ordering::Relaxed),1);
  assert_eq!(group(n,0),Some(0));assert_eq!(group(0,0),Some(0));
 }}
 #[test]fn native_update_spawns_refreshes_moves_and_consumes_only_one_group(){unsafe{
  use crate::win::*;use std::cell::RefCell;
  #[derive(Default)]struct Sim{nodes:BTreeMap<u32,(u64,Box<[u8;0x120]>)>,next:u32,spawns:u32}
  thread_local!{static SIM:RefCell<Sim>=RefCell::new(Sim::default());}
  unsafe extern "system" fn make(_:usize,d:usize)->usize{
   SIM.with(|f|{let mut f=f.borrow_mut();f.next+=1;let uid=(f.next<<8)|2;
    let mut n=Box::new([0u8;0x120]);ptr::copy_nonoverlapping(d as*const u8,n.as_mut_ptr().add(0x20),0xc0);
    ptr::write_unaligned(n.as_mut_ptr().add(0x78)as*mut u32,uid);
    let address=n.as_mut_ptr()as usize;let group=SPAWNING.with(|c|c.get().request.ball);f.nodes.insert(uid,(group,n));address})
  }
  unsafe extern "system" fn spawn(manager:usize,_:usize,lot:i32,kind:u8,a:u8,b:u8,c:u8,_:*const f32)->u8{
   assert_eq!((kind,a,b,c),(0,1,1,0));SIM.with(|f|f.borrow_mut().spawns+=1);
   for slot in 0..3{let mut d=[0u64;32];let p=d.as_mut_ptr()as usize;
    let owner=SPAWNING.with(|c|c.get().slot);
    ptr::write_unaligned((p+0xb8)as*mut i32,lot);ptr::write_unaligned((p+0xaa)as*mut u16,0x41|(u16::from(owner)<<7));
    ptr::write_unaligned((p+0x58)as*mut u32,0x12);ptr::write((p+0xa9)as*mut u8,slot);
    create(manager,p,make);
   }1
  }
  unsafe extern "system" fn lookup(_:usize,uid:u32)->usize{
   SIM.with(|f|f.borrow().nodes.get(&uid).map(|(_,n)|n.as_ptr()as usize).unwrap_or(0))
  }
  unsafe extern "system" fn remove_group(_:usize,uid:u32,award:u8)->u8{
   assert_eq!(award,0);SIM.with(|f|{let mut f=f.borrow_mut();let group=f.nodes.get(&uid).map(|n|n.0);
    if let Some(group)=group{f.nodes.retain(|_,(g,_)|*g!=group);}1})
  }
  unsafe extern "system" fn remove_one(_:usize,uid:u32)->u8{SIM.with(|f|f.borrow_mut().nodes.remove(&uid).is_some()as u8)}
  unsafe extern "system" fn copy_item(dest:usize,src:usize)->usize{ptr::copy_nonoverlapping(src as*const u8,dest as*mut u8,0x108);dest}
  unsafe extern "system" fn destroy_row(_:usize){}
  unsafe extern "system" fn select(dialog:usize)->usize{dialog+0x1778}
  unsafe extern "system" fn bind(_:usize,_:usize,_:i32,_:u8){}
  unsafe extern "system" fn ctor_item(dest:usize,uid:u32){let n=lookup(123,uid);assert_ne!(n,0);ptr::write_unaligned((dest+0x54)as*mut u32,ptr::read_unaligned((n+0x28)as*const u32));}
  unsafe extern "system" fn no_effect(_:usize,_:i32)->u8{0}
  let base=VirtualAlloc(ptr::null_mut(),0x4000000,MEM_RESERVE|MEM_COMMIT,PAGE_EXECUTE_READWRITE)as usize;assert_ne!(base,0);
  for (rva,fun) in [(crate::HAS_EFFECT_RVA,no_effect as*const()as usize),(crate::SPAWN_RVA,spawn as*const()as usize),(crate::potential_fission::LOOKUP_RVA,lookup as*const()as usize),
   (crate::potential_fission::REMOVE_GROUP_RVA,remove_group as*const()as usize),(0x580f70,remove_one as*const()as usize),
   (crate::reward_reroll::ITEM_COPY_RVA,copy_item as*const()as usize),(crate::reward_reroll::ROW_DTOR_RVA,destroy_row as*const()as usize),
   (crate::reward_reroll::SELECT_RVA,select as*const()as usize),(crate::reward_reroll::BIND_RVA,bind as*const()as usize),
   (crate::reward_reroll::ITEM_CTOR_RVA,ctor_item as*const()as usize)]{
   let mut code=vec![0x48,0xb8];code.extend(fun.to_le_bytes());code.extend([0xff,0xe0]);ptr::copy_nonoverlapping(code.as_ptr(),(base+rva)as*mut u8,code.len());
  }
  let mut actor=[0usize;64];let player=actor.as_mut_ptr()as usize;
  let mut stats=[145i32];let effects=0x123456usize;
  ptr::write(player as*mut usize,base+0x2c00000);
  ptr::write((base+0x2c00190)as*mut usize,base+0x1000);
  ptr::write((player+0x190)as*mut usize,effects);
  ptr::write((player+0x198)as*mut usize,stats.as_mut_ptr()as usize);
  unsafe extern "system" fn get_data(actor:usize)->usize{read_ptr(actor+0x198)}
  unsafe extern "system" fn get_discovery(stats:usize,effects:usize)->i32{assert_eq!(effects,0x123456);read_i32(stats)}
  let mut game=[0usize;2];let mut data=[0u64;16];game[1]=data.as_mut_ptr()as usize;
  ptr::write_unaligned((game[1]+8)as*mut i32,0);ptr::write_unaligned((game[1]+0x68)as*mut i32,5);
  ptr::write_unaligned((base+crate::ITEMS_RVA)as*mut usize,123);ptr::write_unaligned((base+crate::GAME_DATA_RVA)as*mut usize,game.as_ptr()as usize);
  *STATE.lock().unwrap()=State::default();SIM.with(|f|*f.borrow_mut()=Sim::default());
  let issue=|r:Request|{assert_eq!(NightembersRewardSubmit(&r),PENDING);update(player,base);let mut reply=Reply::default();assert_eq!(NightembersRewardPoll(r.scope,r.ticket,&mut reply),APPLIED);reply};
  issue(request(BEGIN,1));assert!(STATE.lock().unwrap().events.is_empty());
  for value in [2,3,2,3,20,0,21] {
   ptr::write_unaligned((game[1]+0x68)as*mut i32,value);update(player,base);
  }
  {let s=STATE.lock().unwrap();assert_eq!(s.events.iter().map(|e|e.level).collect::<Vec<_>>(),vec![2,3,20]);
   assert!(s.events.iter().all(|e|e.kind==4&&e.scope==7&&e.ball==0&&e.slot==0&&e.revision==0&&e.good==0));}
  // Install the genuine getter-shaped entry after unknown samples. Existing
  // levels must not acquire a different, later discovery value.
  for (rva,fun) in [(0x1000,get_data as*const()as usize),(DISCOVERY_RVA,get_discovery as*const()as usize)] {
   let mut code=if rva==DISCOVERY_RVA{vec![0x48,0x89,0x5c,0x24,0x08]}else{vec![]};
   code.extend([0x48,0xb8]);code.extend(fun.to_le_bytes());code.extend([0xff,0xe0]);
   ptr::copy_nonoverlapping(code.as_ptr(),(base+rva)as*mut u8,code.len());
  }
  assert_eq!(discovery(player,base),Some(145));
  ptr::write_unaligned((game[1]+0x68)as*mut i32,3);update(player,base);
  assert_eq!(STATE.lock().unwrap().events.len(),3);
  ptr::write_unaligned((game[1]+0x68)as*mut i32,5);
  // Invalid owner stays pending; the same ticket completes when native slot 0
  // becomes available, using source owner 1 rather than remaining queued forever.
  ptr::write_unaligned((game[1]+8)as*mut i32,4);
  let mut pending=request(SPAWN,490);pending.ball=490;
  assert_eq!(NightembersRewardSubmit(&pending),PENDING);update(player,base);
  let mut pending_reply=Reply::default();assert_eq!(NightembersRewardPoll(7,490,&mut pending_reply),PENDING);
  assert_eq!(SIM.with(|f|f.borrow().spawns),0);
  ptr::write_unaligned((game[1]+8)as*mut i32,0);update(player,base);
  assert_eq!(NightembersRewardPoll(7,490,&mut pending_reply),APPLIED);assert!(pending_reply.handles.iter().all(|h|*h!=0));
  let mut cleanup=request(CONSUME,491);cleanup.ball=490;issue(cleanup);
  for raw in 1..=3{
   ptr::write_unaligned((game[1]+8)as*mut i32,raw);
   let mut request=request(SPAWN,500+raw as u64);request.ball=request.ticket;
   let result=issue(request);
   for uid in result.handles{assert_eq!((ptr::read_unaligned((node(base,uid)+0xca)as*const u16)>>7)&3,raw as u16);}
   let count=SIM.with(|f|f.borrow().spawns);assert_eq!(NightembersRewardSubmit(&request),APPLIED);update(player,base);assert_eq!(SIM.with(|f|f.borrow().spawns),count);
   request.kind=CONSUME;request.ticket+=10;issue(request);
  }
  ptr::write_unaligned((game[1]+8)as*mut i32,0);
  let initial_spawns=SIM.with(|f|f.borrow().spawns);
  let a=issue(request(SPAWN,2));
  {let s=STATE.lock().unwrap();let e=s.events.last().unwrap();
   assert_eq!((e.kind,e.good,e.level),(5,145,5));
   assert_eq!((e.ball,e.slot,e.revision,e.reserved),(0,0,0,0));}
  stats[0]=-1;assert_eq!(discovery(player,base),None);stats[0]=145;

  let mut other=request(SPAWN,3);other.ball=3;let b=issue(other);assert_ne!(a.handles,b.handles);
  let an=node(base,a.handles[0]);let bn=node(base,b.handles[0]);
  let ordinary=[0u64;32];let world=ordinary.as_ptr()as usize;
  assert_eq!(group(an,bn),Some(0));assert_eq!(group(bn,an),Some(0));
  assert_eq!(group(an,world),Some(0));assert_eq!(group(world,an),Some(0));
  assert_eq!(group(an,node(base,a.handles[1])),Some(1));
  assert_eq!(group(world,world),None);
  assert_eq!(NightembersRewardSubmit(&request(SPAWN,2)),APPLIED);update(player,base);assert_eq!(SIM.with(|f|f.borrow().spawns),initial_spawns+2);
  let mut sync=request(SYNC,4);sync.revision=1;sync.goods[0]=104;sync.refresh_mask=1;issue(sync);
  assert_eq!(ptr::read_unaligned((node(base,a.handles[0])+0x28)as*const u32),0x40000000|104);
  let cursor=STATE.lock().unwrap().sequence;
  assert!(pickup(123,a.handles[0],base));let mut event=Event::default();assert_eq!(NightembersRewardEvent(7,cursor,&mut event),APPLIED);
  assert_eq!((event.kind,event.revision,event.good,event.level),(3,1,104,5));
  let mut take=request(CONSUME,5);take.revision=1;issue(take);
  assert!(a.handles.into_iter().all(|h|node(base,h)==0));assert!(b.handles.into_iter().all(|h|node(base,h)!=0));
  let mut mv=request(MOVE,6);mv.ball=3;mv.map=0x3c000000;mv.position=[1.,2.,3.];issue(mv);
  let n=node(base,b.handles[1]);assert_eq!(ptr::read_unaligned((n+0x94)as*const u32),mv.map);
  assert_eq!(ptr::read_unaligned((n+0x98)as*const [f32;3]),mv.position);
  let mut shrink=other;shrink.kind=SYNC;shrink.ticket=8;shrink.revision=1;shrink.goods[0]=0;shrink.refresh_mask=2;issue(shrink);
  assert_eq!(node(base,b.handles[0]),0);assert_ne!(node(base,b.handles[1]),0);
  let mut dialog=vec![0u64;0x2000/8];let d=dialog.as_mut_ptr()as usize;
  ptr::write(d as*mut usize,base+0x2c5b020);ptr::write((d+0x1770)as*mut usize,base+0x2c5afe8);
  ptr::write((d+0x1ac8)as*mut usize,3);
  for i in 0..3{let row=d+0x1778+i*0x118;ptr::write((row+8)as*mut u32,b.handles[i]);ptr::write((row+0x64)as*mut u32,0x40000000|other.goods[i]);}
  assert_eq!(enabled(d,base),Some(0)); // first visible row is original slot 1, already refreshed
  assert_eq!(read_ptr(d+0x1ac8),2);assert_eq!(selected(d,base),Some((3,1)));
  assert_eq!(ptr::read((d+0x1780)as*const u32),b.handles[1]);
  assert!(pickup(123,b.handles[0],base)); // tombstoned UID never falls through to an old award
  mv.ticket=9;mv.position=[4.,5.,6.];issue(mv);
  let mut refill=other;refill.kind=SYNC;refill.ticket=10;refill.revision=2;refill.refresh_mask=2;
  let refilled=issue(refill);assert_ne!(refilled.handles[0],b.handles[0]);
  assert_eq!(refilled.handles[1..],b.handles[1..]);
  let n=node(base,refilled.handles[0]);assert_eq!(ptr::read_unaligned((n+0x98)as*const [f32;3]),mv.position);
  assert_eq!(enabled(d,base),Some(0));assert_eq!(read_ptr(d+0x1ac8),3);
  assert_eq!(ptr::read_unaligned((d+0x1780+2*0x118)as*const u32),refilled.handles[0]);
  let mut single=request(SPAWN,11);single.ball=4;single.goods=[100,0,0];let one=issue(single);
  let mut new_dialog=vec![0u64;0x2000/8];let dd=new_dialog.as_mut_ptr()as usize;
  ptr::write(dd as*mut usize,base+0x2c5b020);ptr::write((dd+0x1770)as*mut usize,base+0x2c5afe8);
  ptr::write((dd+0x1ac8)as*mut usize,1);ptr::write((dd+0x1780)as*mut u32,one.handles[0]);
  ptr::write((dd+0x1778+0x64)as*mut u32,0x40000000|100);
  let mut replace=single;replace.kind=SYNC;replace.ticket=12;replace.revision=1;replace.goods=[0,101,102];
  let replaced=issue(replace);assert_eq!(node(base,one.handles[0]),0);
  assert_eq!(enabled(dd,base),Some(1));assert_eq!(read_ptr(dd+0x1ac8),2);
  assert_eq!(selected(dd,base),Some((4,1)));assert_ne!(node(base,replaced.handles[2]),0);
  let deferred=Request{abi:ABI,scope:7,ticket:400,kind:GRANT_GOOD,goods:[99043100,10101,1],..Default::default()};
  assert_eq!(NightembersRewardSubmit(&deferred),PENDING);
  let spawns=SIM.with(|f|f.borrow().spawns);issue(request(END,7));assert_eq!(SIM.with(|f|f.borrow().nodes.len()),0);assert_eq!(SIM.with(|f|f.borrow().spawns),spawns);
  let mut canceled=Reply::default();assert_eq!(NightembersRewardPoll(7,400,&mut canceled),STALE);assert!(STATE.lock().unwrap().queue.is_empty());
  let cursor=STATE.lock().unwrap().sequence;
  ptr::write_unaligned((game[1]+0x68)as*mut i32,2);update(player,base);
  assert_eq!(STATE.lock().unwrap().sequence,cursor);
  let mut begin=request(BEGIN,13);begin.scope=8;issue(begin);update(player,base);
  let mut observed=Event::default();assert_eq!(NightembersRewardEvent(8,cursor,&mut observed),APPLIED);
  assert_eq!((observed.kind,observed.scope,observed.level),(5,8,2));
  update(player,base);assert_eq!(STATE.lock().unwrap().sequence,cursor+1);
  *STATE.lock().unwrap()=State::default();assert_ne!(VirtualFree(base as*mut _,0,MEM_RELEASE),0);
 }}
}

#[cfg(test)]mod extended_level_tests {use super::*;#[test]fn levels_16_through_20_keep_individual_discovery_without_duplicate_balls(){let mut s=State{scope:77,..Default::default()};for n in 16..=20{s.observe_level(n,Some(100+n as u32));s.observe_level(n,Some(999));}assert_eq!(s.events.iter().map(|v|(v.level,v.good)).collect::<Vec<_>>(),(16..=20).map(|n|(n,100+n as u32)).collect::<Vec<_>>());}}
