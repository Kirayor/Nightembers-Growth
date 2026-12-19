//! Low-HP accepted direct hits keep the pre-impact pose; native BulletMan emits.
use crate::{has_effect,read_i32,read_ptr,native_actor};
use std::{ptr,sync::Mutex};
#[derive(Default)]struct State{actor:usize,identity:u64,remaining:f64,request:Option<([f32;4],f64)>,before:Option<(usize,[f32;4])>}
static STATE:Mutex<Option<State>>=Mutex::new(None);
pub unsafe fn before(actor:usize,hit:usize,base:usize){
 if actor==0||hit==0||!crate::is_local(actor,base)||!has_effect(actor,8849200,base)||!crate::spatial_ready(actor){return;}
 let p=crate::position(actor,base);if !p[..3].iter().all(|v|v.is_finite()){return;}
 if let Ok(mut s)=STATE.lock(){let s=s.get_or_insert_with(State::default);bind(s,actor,read_ptr(actor+8)as u64);s.before=Some((hit,p));}
}
fn bind(s:&mut State,actor:usize,identity:u64){if s.actor!=actor||s.identity!=identity{*s=State{actor,identity,..State::default()};}}
pub unsafe fn accepted(actor:usize,hit:usize,before:i32,base:usize){
 if actor==0||hit==0||!crate::is_local(actor,base)||!has_effect(actor,8849200,base)||has_effect(actor,crate::reward_cycle_runtime::RESET,base){return;}
 let stats=native_actor::stats(actor);if stats==0||native_actor::incapacitated(actor,stats){return;}let hp=read_i32(stats+0x140);let max=read_i32(stats+0x144);
 if hp<=0||max<=0||before<=hp||i64::from(hp)*5>i64::from(max)*2{return;}
 {let Ok(mut store)=STATE.lock()else{return;};let s=store.get_or_insert_with(State::default);bind(s,actor,read_ptr(actor+8)as u64);let Some((h,p))=s.before.take()else{return;};if h!=hit||s.remaining>0.||s.request.is_some(){return;}s.request=Some((p,2.));}
 let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);if apply(actor,8849201,0)==0{if let Ok(mut s)=STATE.lock(){if let Some(s)=s.as_mut(){s.request=None;}}}
}
pub unsafe fn update(actor:usize,base:usize,dt:f32){
 let Ok(mut store)=STATE.lock()else{return;};let s=store.get_or_insert_with(State::default);bind(s,actor,if actor==0{0}else{read_ptr(actor+8)as u64});
 if actor==0||!has_effect(actor,8849200,base)||has_effect(actor,crate::reward_cycle_runtime::RESET,base){*store=None;return;}
 if dt.is_finite()&&dt>0.&&dt<=1.{s.remaining=(s.remaining-f64::from(dt)).max(0.);if let Some((_,age))=s.request.as_mut(){*age-=f64::from(dt);if *age<=0.{s.request=None;}}}
 let stats=native_actor::stats(actor);if stats==0||native_actor::incapacitated(actor,stats){s.request=None;s.before=None;}
}
type Emit=unsafe extern "system" fn(usize,usize,usize,usize)->usize;
pub unsafe fn emit(original:Emit,manager:usize,out:usize,input:usize,error:usize)->usize{
 if input==0||!(read_i32(input+8)==8849201||matches!(read_i32(input+0x14),8849201|8849202)){return crate::noisy_ground::emit(original,manager,out,input,error);}
 let base=crate::BASE.load(std::sync::atomic::Ordering::Acquire);
 let request=STATE.lock().ok().and_then(|s|s.as_ref().and_then(|s|(s.identity==ptr::read_unaligned(input as*const u64)&&s.remaining<=0.&&crate::ACTIVE.load(std::sync::atomic::Ordering::Acquire)&&crate::is_local(s.actor,base)&&has_effect(s.actor,8849200,base)&&!has_effect(s.actor,crate::reward_cycle_runtime::RESET,base)).then_some(s.request).flatten()));
 let result=crate::noisy_ground::fixed_emit(original,manager,out,input,error,request.map(|r|r.0),8849202);
 if request.is_some()&&out!=0&&read_i32(out)>=0{if let Ok(mut s)=STATE.lock(){if let Some(s)=s.as_mut(){s.remaining=30.;s.request=None;}}}
 result
}
pub fn reset(){if let Ok(mut s)=STATE.lock(){*s=None;}}
