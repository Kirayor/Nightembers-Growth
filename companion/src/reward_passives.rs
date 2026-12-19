//! Persistent reward effects plus the Full Moon Queen's native frost pulse.
use std::sync::Mutex;
pub const EFFECTS:[i32;80]=[99045000,99045001,99045002,99045003,99045004,crate::strength::OWNER,crate::ultimate_awakening::OWNER,crate::ultimate_unstoppable::OWNER,crate::ultimate_challenge::OWNER,crate::runtime::ULTIMATE,crate::sniper::OWNER,crate::momentum::OWNER,crate::escape::OWNER,crate::runtime::DRINKING,crate::runtime::REGEN,crate::crystal::OWNER,crate::cat::OWNER,crate::chant::OWNER,crate::ambulance::OWNER,crate::erosion::OWNER,crate::sword::OWNER,crate::arts::OWNER,crate::archmage::OWNER,crate::heartstealer::OWNER,crate::echo_cast::OWNER,crate::marking::OWNER,crate::basics::OWNER,crate::metal::OWNER,99045200,99045201,99045210,99045211,99045212,95002500,95003000,95002200,8818600,8818700,8818800,8847900,8848000,8841100,8841200,8821700,8821800,8821900,8822000,8817200,8841000,8845900,8846000,8846800,8846900,8847000,8847100,8847400,8847500,95003600,8842000,8848600,8861500,95000100,95001500,95001800,95004300,8849900,8862000,8861100,8849200,8848500,8820200,8861600,99045700,8819500,8819600,8870100,8860600,8841600,8818500,8847200];
static OWNED:Mutex<[bool;80]>=Mutex::new([false;80]);
// An issued attachment can become visible after its immediate readback failed.
// END must retire that partial attachment too, without acknowledging its grant.
static REQUESTED:Mutex<[bool;80]>=Mutex::new([false;80]);
static RETIRING:Mutex<[bool;80]>=Mutex::new([false;80]);
unsafe fn retire_pending(player:usize,base:usize){
 if let Ok(mut pending)=RETIRING.lock(){for(i,on)in pending.iter_mut().enumerate(){if *on&&crate::reward_tiers::retire(player,base,EFFECTS[i]){*on=false;}}}
}
const FROST_PULSE:i32=99045100;
#[derive(Default)]struct FrostClock{actor:usize,stats:usize,last:u64,next:u64}
impl FrostClock{
 fn due(&mut self,actor:usize,stats:usize,active:bool,now:u64)->bool{
  if !active||actor==0||stats==0{*self=Self::default();return false;}
  if self.actor!=actor||self.stats!=stats||now<self.last||now.saturating_sub(self.last)>1500{
   *self=Self{actor,stats,last:now,next:now.saturating_add(1000)};return false;
  }
  self.last=now;
  if now<self.next{return false;}
  self.next=now.saturating_add(1000);true
 }
}
static FROST:Mutex<FrostClock>=Mutex::new(FrostClock{actor:0,stats:0,last:0,next:0});
pub fn valid(effect:u32)->bool{EFFECTS.contains(&(effect as i32))}
unsafe fn ensure(player:usize,base:usize,effect:i32)->bool{
 if player==0||base==0||crate::read_ptr(player+0x190)==0{return false;}
 if crate::reward_upgrades::ROOTS.contains(&effect){return crate::reward_upgrades::ensure(player,base,effect);}
 if effect==95000100&&!crate::has_effect(player,95000101,base){
  let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);apply(player,95000101,0);if !crate::has_effect(player,95000101,base){return false;}
 }
 if !crate::has_effect(player,effect,base){
  let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);
  apply(player,effect,0);
 }
 crate::has_effect(player,effect,base)
}
pub unsafe fn grant(player:usize,base:usize,effect:u32)->bool{
 let Some(i)=EFFECTS.iter().position(|id|*id==effect as i32)else{return false;};
 // Late receipts of a lower tier must not downgrade or re-enable it.
 if OWNED.lock().is_ok_and(|owned|EFFECTS.iter().enumerate().any(|(j,id)|owned[j]&&crate::reward_tiers::supersedes(*id,EFFECTS[i]))){
  if let Ok(mut pending)=RETIRING.lock(){pending[i]=true;}retire_pending(player,base);return true;
 }
 if let Ok(mut requested)=REQUESTED.lock(){requested[i]=true;}
 if !ensure(player,base,EFFECTS[i]){return false;}
 if let Some(c)=crate::reward_tiers::controller(EFFECTS[i]){if !ensure(player,base,c){return false;}}
 {let Ok(mut owned)=OWNED.lock()else{return false;};owned[i]=true;
  let Ok(mut pending)=RETIRING.lock()else{return false;};pending[i]=false;
  for(j,id)in EFFECTS.iter().enumerate(){if crate::reward_tiers::supersedes(EFFECTS[i],*id){owned[j]=false;pending[j]=true;}}
 }
 retire_pending(player,base);
 if let Ok(mut requested)=REQUESTED.lock(){requested[i]=false;}
 if let Some(carrier)=crate::reward_tiers::carrier(EFFECTS[i]){ensure(player,base,carrier);}
 if EFFECTS[i]==crate::reward_limiter::OWNER{return crate::reward_limiter::acquired(player,base);}true
}
static MAINTENANCE:Mutex<(u64,usize,usize,u64)>=Mutex::new((0,0,0,0));
pub unsafe fn update(player:usize,base:usize){
 crate::reward_diagnostics::update(player,base);
 let scope=crate::reward_bridge::current_scope();
 if scope==0{return;}
 let stats=if player!=0{crate::native_actor::stats(player)}else{0};
 let alive=stats!=0&&!crate::native_actor::incapacitated(player,stats);
 let now=crate::GetTickCount64();
 let manager=if alive{crate::read_ptr(player+0x190)}else{0};
 let maintain=MAINTENANCE.lock().is_ok_and(|mut last|{
  if manager==0{*last=(0,0,0,0);return false;}
  if (last.0,last.1,last.2)==(scope,player,manager)&&now.saturating_sub(last.3)<250{return false;}
  *last=(scope,player,manager,now);true
 });
 let owned=OWNED.lock().map(|v|*v).unwrap_or([false;80]);
 if maintain{
  // Native attach readback can settle on a later update. Reconcile durable
  // passives without retrying them on every frame or on a dead actor.
  ensure(player,base,crate::level_rewards::EXPEDITION);
  for (i,on) in owned.into_iter().enumerate(){
   if on{ensure(player,base,EFFECTS[i]);if let Some(c)=crate::reward_tiers::controller(EFFECTS[i]){ensure(player,base,c);}}
  }
  retire_pending(player,base);
 }
 crate::reward_tiers::parry(player,base);
 crate::reward_morebuff::update(player,base);
 let active=owned[3]&&stats!=0&&!crate::native_actor::incapacitated(player,stats)
  &&crate::has_effect(player,EFFECTS[3],base);
 let due=FROST.lock().map(|mut clock|clock.due(player,stats,active,crate::GetTickCount64())).unwrap_or(false);
 if due{
  let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);
  // Every pulse reaches the engine even if the prior frost effect exists.
  // Threshold, resistance and buildup remain native.
  apply(player,FROST_PULSE,0);
 }
}
pub unsafe fn clear(player:usize,base:usize)->bool{
 retire_pending(player,base);
 crate::reward_blink::reset();
 crate::reward_contract::reset();
 crate::reward_team::reset();
 if let Ok(mut clock)=FROST.lock(){*clock=FrostClock::default();}
 let Ok(mut owned)=OWNED.lock()else{return false;};
 if let Ok(mut requested)=REQUESTED.lock(){for i in 0..80{owned[i]|=requested[i];requested[i]=false;}}
 // Native menu selection may insert its neutral text carrier before the
 // helper grants the actual ability. Retire those carriers in this scope too.
 if player!=0&&base!=0&&crate::read_ptr(player+0x190)!=0{
  let manager=crate::read_ptr(player+0x190);
  let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);
  for id in (99044000..99044084).chain([crate::level_rewards::EXPEDITION,crate::reward_team::SUPPORT]){if crate::has_effect(player,id,base){remove(manager,id);if crate::has_effect(player,id,base){return false;}}}
 }
 if !owned.iter().any(|v|*v){return true;}
 if player==0||base==0{return false;}
 let manager=crate::read_ptr(player+0x190);if manager==0{return false;}
 let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);
 if owned[77]&&!crate::reward_afflictions::clear(base){return false;}
 for id in [8818501,8818502,8818504]{if owned[78]{remove(manager,id);if crate::has_effect(player,id,base){return false;}}}
 if owned[71]&&!crate::reward_limiter::clear_reward(player,base){return false;}
 // HKS owns act(2001). Retire its request and wait for the HKS reset receipt
 // before clearing ownership/cooldown; do not strand a fivefold motion scale.
 if crate::has_effect(player,crate::reward_blink::MOTION_RECEIPT,base){remove(manager,crate::reward_blink::REQUEST);return false;}
 for effect in [8820201,8820202,8861601,8870101,8870102,8870103].into_iter().chain(8861612..=8861640){remove(manager,effect);if crate::has_effect(player,effect,base){return false;}}
 if owned[63]&&!crate::spirit_runtime::clear_reward(player,base){return false;}
 for (index,children) in [(62,vec![95001501]),(63,vec![95001802,95001805,95001806]),(64,(95004301..=95004309).chain(95004311..=95004370).chain(95004390..=95004392).collect::<Vec<_>>())]{
  if owned[index]{for effect in children{remove(manager,effect);if crate::has_effect(player,effect,base){return false;}}}
 }
 if owned[62]{crate::noisy::reset_reward();}
 if owned[64]{crate::wraith::reset();}
 if owned[65]&&!crate::reward_contact::clear(base){return false;}
 for (index,child)in [(67,8861101),(68,8849201)]{if owned[index]{remove(manager,child);if crate::has_effect(player,child,base){return false;}}}
 if owned[68]{crate::reward_substitute::reset();}
 if owned[3]{remove(manager,FROST_PULSE);if crate::has_effect(player,FROST_PULSE,base){return false;}}
 for (index,children) in [(6,&[95003801,95003802][..]),(7,&[95003901][..]),(9,&[95000402,95000403][..]),(11,&[95003702,95003703][..]),(12,&[95001201,95001202,95001203,95001204][..])]{
  if owned[index]{for effect in children{remove(manager,*effect);if crate::has_effect(player,*effect,base){return false;}}}
 }
 for (index,children) in [(13,(0..crate::runtime::DRINK_STACKS).map(crate::runtime::drinking_effect).chain(95000520..=95000540).chain([95000502,95000504,95000505,95000506,95000507,95000508,95000509]).collect::<Vec<_>>()),(14,vec![95000601,95000602,95000603]),(15,vec![95000701,95000702]),(16,vec![95000801]),(17,vec![6999920,6999921,95002001]),(18,vec![95003401])]{
  if owned[index]{for effect in children{remove(manager,effect);if crate::has_effect(player,effect,base){return false;}}}
 }
 for (index,children) in [(20,&[95000912,95000904,95000940,95000941,95000944,95000952,95000960,95000968,95000908,95000916,95000910,95000920,95000921,95000922,95000923,95000924,95000925,95000926,95000927,95000928,95000929,95000930,95000931,95000932,95000933,95000934,95000935][..]),(21,&[6999800,6999801,6999802,6999803,6999804,6999805][..]),(22,&[6999936,6999937,6999938,6999939,6999940,6999941][..]),(23,&[95002701,95002702,95002703,95002704,95002705,95002706,95002707,95002708][..]),(24,&[95003512,95003513,95003514,95003515,95003516,95003517][..]),(25,&[95004201,95004202,95004203,95004204][..]),(26,&[95004401,95004402,95004403,95004404,95004405,95004406,95004407][..]),(27,&[95004601,95004602,95004603][..])]{
  if owned[index]{for effect in children{remove(manager,*effect);if crate::has_effect(player,*effect,base){return false;}}}
 }

 for (range,children) in [(28..30,(95002300..=95002303).chain(6999960..=6999967).chain(99045300..=99045302).chain(99045310..=99045312).collect::<Vec<_>>()),(30..33,(95002400..=95002408).chain(99045320..=99045322).collect::<Vec<_>>()),(33..34,(95002501..=95002511).collect::<Vec<_>>()),(34..35,vec![95003001])]{
  if range.into_iter().any(|i|owned[i]){for effect in children{remove(manager,effect);if crate::has_effect(player,effect,base){return false;}}}
 }
 if owned[28]||owned[29]{crate::slingshot_runtime::reset_reward();}
 if owned[30]||owned[31]||owned[32]{crate::parry_turn::reset_reward();}
 if owned[33]{crate::night_blessing::reset_reward();}
 if owned[34]{crate::death_dance::reset_reward();}
 if owned[35]{crate::devils_gaze_runtime::reset_reward();}
 for i in 36..41{if owned[i]{let child=EFFECTS[i]+1;remove(manager,child);if crate::has_effect(player,child,base){return false;}}}
 if owned[36..43].iter().any(|v|*v){crate::reward_morebuff::reset();}
 if owned[47]{for effect in (8817201..=8817203).chain(8817210..=8817229){remove(manager,effect);if crate::has_effect(player,effect,base){return false;}}}
 if owned[43..49].iter().any(|v|*v){crate::reward_support::reset();}
 if owned[49..57].iter().any(|v|*v){if !crate::reward_upgrades::clear(player,base){return false;}crate::echo_cast::reset_reward();}
 if owned[57]{crate::snack::reset(player,base);}
 for(index,child)in[(60,8861501),(61,95000101)]{if owned[index]{remove(manager,child);if crate::has_effect(player,child,base){return false;}}}
 if owned[20]{
  crate::SWORD_CAST_PLAYER.store(0,std::sync::atomic::Ordering::Release);crate::SWORD_LAST_CAST.store(0,std::sync::atomic::Ordering::Release);
  crate::SWORD_CAST_MAGIC.store(-1,std::sync::atomic::Ordering::Release);crate::SWORD_CAST_HAND.store(-1,std::sync::atomic::Ordering::Release);crate::sword_projectile::reset_reward();
 }
 if owned[21]{if let Some(state)=crate::ARTS.get(){let Ok(mut state)=state.lock()else{return false;};state.reset_reward();}}
 if owned[22]{if let Some(state)=crate::MAGE.get(){let Ok(mut state)=state.lock()else{return false;};state.reset_reward();}crate::archmage_cost::clear();}
 if owned[23]{crate::heartstealer::reset(player,base);}
 if owned[24]{crate::echo_cast::reset_reward();}
 if owned[25]{crate::marking::reset();}
 if owned[27]{crate::metal::reset();}
 if owned[13]||owned[14]{if let Some(runtime)=crate::RUNTIME.get(){let Ok(mut state)=runtime.lock()else{return false;};state.clear_flask_rewards();}}
 if owned[13]{if let Some(state)=crate::FLASKS.get(){let Ok(mut state)=state.lock()else{return false;};*state=crate::flasks::Flasks::default();}}
 if owned[15]{if let Some(state)=crate::SHELL.get(){let Ok(mut state)=state.lock()else{return false;};*state=crate::crystal::Shell::default();}}
 if owned[16]{
  if let Some(state)=crate::CAT.get(){let Ok(mut state)=state.lock()else{return false;};*state=crate::cat::Cat::default();}
  if let Some(state)=crate::CAT_LANDING.get(){let Ok(mut state)=state.lock()else{return false;};*state=crate::cat_jump::Landing::default();}
 }
 if owned[17]{if let Some(state)=crate::CHANT.get(){let Ok(mut state)=state.lock()else{return false;};*state=crate::chant::Chant::default();}}
 if owned[18]{if !crate::ambulance::reset_reward(){return false;}}
 if owned[8]{
  crate::ultimate_challenge::clear(player,base);
  if crate::has_effect(player,crate::ultimate_challenge::BUFF,base){return false;}
 }
 if owned[9]{if let Some(runtime)=crate::RUNTIME.get(){
  let Ok(mut state)=runtime.lock() else{return false;};state.clear_ultimate();
 }}
 if owned[11]{crate::momentum::reset(player,base);}
 if owned[12]{
  crate::ESCAPE_PLAYER.store(0,std::sync::atomic::Ordering::Release);
  if let Some(state)=crate::ESCAPE.get(){let Ok(mut state)=state.lock()else{return false;};*state=crate::escape::Escape::default();}
 }
 for (i,on) in owned.iter_mut().enumerate(){
  if *on{remove(manager,EFFECTS[i]);if !crate::has_effect(player,EFFECTS[i],base){*on=false;}}
 }
 !owned.iter().any(|v|*v)
}
#[cfg(test)]mod tests{
 use super::*;
 use std::ptr;
 #[test]fn frost_waits_one_second_and_never_catches_up_after_down_or_reload(){
  let mut c=FrostClock::default();
  assert!(!c.due(1,2,true,100));assert!(!c.due(1,2,true,1099));
  assert!(c.due(1,2,true,1100));assert!(!c.due(1,2,true,1100));
  assert!(!c.due(1,2,false,1200));assert!(!c.due(1,2,true,5000));
  assert!(c.due(1,2,true,6000));
  assert!(!c.due(1,3,true,6100));assert!(c.due(1,3,true,7100));
  assert!(!c.due(1,3,true,20000));assert!(c.due(1,3,true,21000));
  assert!(!c.due(1,3,true,20));assert!(c.due(1,3,true,1020));
 }
 #[link(name="kernel32")]extern "system"{
  fn VirtualAlloc(p:*mut u8,n:usize,kind:u32,protection:u32)->*mut u8;
  fn VirtualFree(p:*mut u8,n:usize,kind:u32)->i32;
 }
 fn children()->Vec<i32>{let mut v=vec![95001004,95000101,8861501,95003801,95003802,95003901,95004001,95000402,95000403,95003702,95003703,95001201,95001202,95001203,95001204];v.extend([95000502,95000504,95000505,95000506,95000507,95000508,95000509,95000601,95000602,95000603,95000701,95000702,95000801,6999920,6999921,95002001,95003401]);v.extend([6999936,6999937,6999938,6999939,6999940,6999941,6999800,6999801,6999802,6999803,6999804,6999805,95000912,95000904,95000940,95000941,95000944,95000952,95000960,95000968,95000908,95000916,95000910,95000920,95000921,95000922,95000923,95000924,95000925,95000926,95000927,95000928,95000929,95000930,95000931,95000932,95000933,95000934,95000935,95002701,95002702,95002703,95002704,95002705,95002706,95002707,95002708,95004201,95004202,95004204,95004203,95004401,95004402,95004403,95004407,95004404,95004405,95004406,95004603,95004601,95004602,95003512,95003513,95003514,95003515,95003516,95003517]);v.extend((95002300..=95002303).chain(6999960..=6999967).chain(99045300..=99045302).chain(99045310..=99045312).chain(95002400..=95002408).chain(99045320..=99045322).chain(95002501..=95002511).chain([95003001]));v.extend([8818601,8818701,8818801,8847901,8848001]);v.extend((8817201..=8817203).chain(8817210..=8817229));v.extend([8818501,8818502,8818504]);v.extend([8870101,8870102,8870103,8870104,99045701,8820201,8820202,8861601]);v.extend(8861612..=8861640);v.extend([8861101,8849201,95001501,95001802,95001805,95001806]);v.extend((95004301..=95004309).chain(95004311..=95004370).chain(95004390..=95004392));v.extend(95000520..=95000540);v.extend((0..crate::runtime::DRINK_STACKS).map(crate::runtime::drinking_effect));v}
 #[repr(C)]struct Sim{present:[bool;80],children:Vec<bool>,calls:u32,other:bool,fail:bool,menu:[bool;84]}
 unsafe extern "system" fn has(manager:usize,effect:i32)->u8{
  if (99044000..99044084).contains(&effect){return (&*(manager as*const Sim)).menu[(effect-99044000)as usize]as u8;}
  let s=&*(manager as*const Sim);if let Some(i)=children().iter().position(|id|*id==effect){return s.children[i] as u8;}EFFECTS.iter().position(|id|*id==effect).is_some_and(|i|s.present[i])as u8
 }
 unsafe extern "system" fn apply(player:usize,effect:i32,_:u8)->u8{
  let s=&mut*(crate::read_ptr(player+0x190)as*mut Sim);
  if (99044000..99044084).contains(&effect){
   if s.fail{return 0;}
   s.menu[(effect-99044000)as usize]=true;
   return 1;
  }
  s.calls+=1;
  if s.fail{return 0;}if let Some(i)=EFFECTS.iter().position(|id|*id==effect){s.present[i]=true;}else if let Some(i)=children().iter().position(|id|*id==effect){s.children[i]=true;}else{panic!("Unknown effect {effect}");}1
 }
 unsafe extern "system" fn remove(manager:usize,effect:i32)->u8{
  if (99044000..99044084).contains(&effect){(&mut*(manager as*mut Sim)).menu[(effect-99044000)as usize]=false;return 1;}
  let s=&mut*(manager as*mut Sim);if let Some(i)=EFFECTS.iter().position(|id|*id==effect){s.present[i]=false;}if let Some(i)=children().iter().position(|id|*id==effect){s.children[i]=false;}1
 }
 #[test]fn native_call_receipt_restore_and_owned_only_cleanup(){unsafe{
  *OWNED.lock().unwrap()=[false;80];
  let base=VirtualAlloc(ptr::null_mut(),0x600000,0x3000,0x40);assert!(!base.is_null());
  for (rva,fun) in [(crate::HAS_EFFECT_RVA,has as*const()as usize),
   (crate::APPLY_SELF_RVA,apply as*const()as usize),(crate::REMOVE_EFFECT_RVA,remove as*const()as usize)]{
   let mut code=vec![0x48,0xb8];code.extend(fun.to_le_bytes());code.extend([0xff,0xe0]);
   ptr::copy_nonoverlapping(code.as_ptr(),base.add(rva),code.len());
  }
  let mut s=Sim{present:[false;80],children:vec![false;children().len()],calls:0,other:true,fail:false,menu:[true;84]};let mut actor=[0usize;256];let mut modules=[0usize;16];let mut stats=[0usize;64];modules[0]=stats.as_mut_ptr()as usize;actor[0x1b8/8]=modules.as_mut_ptr()as usize;ptr::write((modules[0]+0x140)as*mut i32,100);
  let mut limiter_data=[0i32;0x100];limiter_data[0x68/4]=20;actor[0x5a0/8]=limiter_data.as_mut_ptr()as usize;
  let player=actor.as_mut_ptr()as usize;ptr::write((player+0x190)as*mut usize,&mut s as*mut Sim as usize);
  assert!(ensure(player,base as usize,crate::level_rewards::EXPEDITION));s.calls=0;
  assert!(clear(player,base as usize));assert_eq!(s.menu,[false;84]);assert!(s.other);
  assert!(grant(player,base as usize,EFFECTS[0]as u32));
  assert!(grant(player,base as usize,EFFECTS[0]as u32));assert_eq!(s.calls,1);
  let carrier=crate::reward_tiers::carrier(EFFECTS[0]).unwrap();
  assert!(s.menu[(carrier-99044000)as usize]);
  s.present[0]=false;assert!(ensure(player,base as usize,EFFECTS[0]));assert_eq!(s.calls,2);
  s.fail=true;assert!(!grant(player,base as usize,EFFECTS[1]as u32));
  let mut expected=[false;80];expected[0]=true;assert_eq!(*OWNED.lock().unwrap(),expected);
  assert!(!grant(player,base as usize,123));
  s.fail=false;
  assert!(grant(player,base as usize,EFFECTS[2]as u32));
  assert!(grant(player,base as usize,EFFECTS[3]as u32));
  assert!(grant(player,base as usize,EFFECTS[4]as u32));
  assert!(grant(player,base as usize,crate::strength::OWNER as u32));
  assert!(grant(player,base as usize,crate::ultimate_awakening::OWNER as u32));
  assert!(grant(player,base as usize,crate::ultimate_unstoppable::OWNER as u32));
  assert!(grant(player,base as usize,crate::ultimate_challenge::OWNER as u32));
  assert!(grant(player,base as usize,crate::runtime::ULTIMATE as u32));
  for (i,effect) in EFFECTS.iter().enumerate().skip(10){
   if i>=49{s.present[i]=true;} // Adopt an already-inserted native variant; fresh attribute choice has its own fixture.
   assert!(grant(player,base as usize,*effect as u32));
   s.present[i]=false;assert!(ensure(player,base as usize,*effect));
   assert!(s.present[i]);
  }
  // Higher tiers retire lower roots, children and neutral menu carriers.
  assert!(!s.present[28]);assert!(s.present[29]);
  assert!(grant(player,base as usize,99045200));assert!(!s.present[28]);
  s.present[28]=true; // Even a lingering native root cannot stack its damage tier.
  let before=s.calls;crate::reward_tiers::jump(player,base as usize,Some(crate::slingshot::BUFFS[2]));
  assert_eq!(s.calls-before,1);
  assert!(!s.children[children().iter().position(|v|*v==99045302).unwrap()]);
  assert!(s.children[children().iter().position(|v|*v==99045312).unwrap()]);
  crate::reward_tiers::jump(player,base as usize,None);
  for id in [99045302,99045312]{assert!(!s.children[children().iter().position(|v|*v==id).unwrap()]);}
  s.present[28]=false;crate::reward_tiers::jump(player,base as usize,Some(crate::slingshot::BUFFS[1]));
  assert!(!s.children[children().iter().position(|v|*v==99045301).unwrap()]);
  assert!(s.children[children().iter().position(|v|*v==99045311).unwrap()]);
  s.children[children().iter().position(|v|*v==crate::parry::COUNTER).unwrap()]=true;
  let before=s.calls;crate::reward_tiers::parry(player,base as usize);assert_eq!(s.calls-before,1);
  for id in 99045320..=99045322{assert_eq!(s.children[children().iter().position(|v|*v==id).unwrap()],id==99045322);}
  // Damage tier leasing cannot issue the shared recovery pulse or shield.
  for id in [crate::parry::RECOVERY,95002408]{assert!(!s.children[children().iter().position(|v|*v==id).unwrap()]);}
  s.children[children().iter().position(|v|*v==crate::parry::COUNTER).unwrap()]=false;
  crate::reward_tiers::parry(player,base as usize);
  for id in 99045320..=99045322{assert!(!s.children[children().iter().position(|v|*v==id).unwrap()]);}
  s.children=vec![true;children().len()];
  for f in crate::reward_tiers::FAMILIES{for id in &f[..f.len()-1]{assert!(crate::reward_tiers::retire(player,base as usize,*id));}}
  assert!(!clear(player,base as usize));assert!(!s.children[children().iter().position(|v|*v==crate::reward_blink::REQUEST).unwrap()]);
  s.children[children().iter().position(|v|*v==crate::reward_blink::MOTION_RECEIPT).unwrap()]=false; // HKS reset acknowledged.
  assert!(clear(player,base as usize));assert_eq!(s.children,vec![false;children().len()]);assert!(s.other);assert_eq!(s.present,[false;80]);
  assert_eq!(*OWNED.lock().unwrap(),[false;80]);VirtualFree(base,0,0x8000);
 }}
}
