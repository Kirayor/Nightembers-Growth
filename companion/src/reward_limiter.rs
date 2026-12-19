//! Private cap views and one native absolute-level request, never raw stat writes.
use crate::{has_effect,read_ptr,read_i32,native_actor,ACTIVE,BASE};
use std::{ptr,cell::RefCell,sync::{Mutex,atomic::{AtomicPtr,Ordering}}};
pub const OWNER:i32=8861600;
pub const PAID:i32=8861601;
pub const TARGET:i32=8861610;
pub const CAP_RVA:usize=0xe81650;
pub const GROW_RVA:usize=0x209bc0;
pub const LEVEL_RVA:usize=0x7ecd70;
pub static CAP_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static LEVEL_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub unsafe extern "system" fn level(request:*const i32)->usize{
 let original:unsafe extern "system" fn(*const i32)->usize=std::mem::transmute(LEVEL_ORIGINAL.load(Ordering::Acquire));
 let result=original(request);let base=BASE.load(Ordering::Acquire);
 if ACTIVE.load(Ordering::Acquire)&&base!=0{crate::reward_bridge::observe_current_level(actor(base),base);}
 result
}
thread_local!{static SHADOW:RefCell<[Box<[u8;0x2f0]>;4]>=RefCell::new(std::array::from_fn(|_|Box::new([0;0x2f0])));}
static ISSUED:Mutex<Option<(u64,u64,i32)>>=Mutex::new(None);
const CALLERS:[usize;4]=[0x6710c1,0x7cc02b,0x826363,0xa3f6f3];
unsafe fn actor(base:usize)->usize{let w=read_ptr(base+crate::WORLD_RVA);if w==0{0}else{read_ptr(w+0x174e8)}}
unsafe extern "system" fn cap(out:usize,caller:usize)->usize{
 let original:unsafe extern "system" fn(usize)->usize=std::mem::transmute(CAP_ORIGINAL.load(Ordering::Acquire));let result=original(out);let base=BASE.load(Ordering::Acquire);
 if !ACTIVE.load(Ordering::Acquire)||out==0{return result;}let Some(index)=caller.checked_sub(base).and_then(|r|CALLERS.iter().position(|v|*v==r))else{return result;};let p=actor(base);
 if p==0||!has_effect(p,OWNER,base)||has_effect(p,crate::reward_cycle_runtime::RESET,base){return result;}let row=read_ptr(out);if row==0{return result;}
 SHADOW.with(|s|{let mut rows=s.borrow_mut();let copy=&mut rows[index];ptr::copy_nonoverlapping(row as*const u8,copy.as_mut_ptr(),0x2f0);let cap=if has_effect(p,8843000,base){30u16}else{20};ptr::write_unaligned(copy.as_mut_ptr().add(0x6e)as*mut u16,cap);ptr::write_unaligned(out as*mut usize,copy.as_ptr()as usize);});result
}
#[unsafe(naked)]pub unsafe extern "system" fn cap_detour(){core::arch::naked_asm!("mov rdx,[rsp]","jmp {callback}",callback=sym cap);}
unsafe fn set(actor:usize,id:i32,base:usize)->bool{if !has_effect(actor,id,base){let add:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);add(actor,id,0);}has_effect(actor,id,base)}
pub unsafe fn acquired(p:usize,base:usize)->bool{
 if p==0||!has_effect(p,OWNER,base){return false;}if has_effect(p,PAID,base){return true;}
 let gd=read_ptr(p+0x5a0);if gd==0{return false;}let level=read_i32(gd+0x68);if !(1..=30).contains(&level){return false;}
 let target=(2..=30).find(|n|has_effect(p,TARGET+n,base));
 if let Some(target)=target{if level>=target{return set(p,PAID,base);}return false;}
 let cap=if has_effect(p,8843000,base){30}else{20};if level>=cap{return set(p,PAID,base);}
 set(p,TARGET+level+1,base);false
}
pub unsafe fn update(p:usize,base:usize){
 if p==0||!has_effect(p,OWNER,base)||has_effect(p,crate::reward_cycle_runtime::RESET,base){return;}
 if acquired(p,base){return;}let stats=native_actor::stats(p);if stats==0||native_actor::incapacitated(p,stats)||!crate::spatial_ready(p){return;}
 let Some(target)=(2..=30).find(|n|has_effect(p,TARGET+n,base))else{return;};
 let identity=(crate::reward_bridge::current_scope(),read_ptr(p+8)as u64,target);if identity.0==0{return;}
 let gd=read_ptr(p+0x5a0);let game=read_ptr(base+crate::GAME_DATA_RVA);
 if gd==0||game==0||read_ptr(game+8)!=gd||!crate::is_local(p,base)||read_ptr(base+0x3c149d8)==0{return;}
 let get:unsafe extern "system" fn(usize,*mut u8,i32)->*mut u8=std::mem::transmute(base+GROW_RVA);let mut growth=[0u8;28];if get(gd,growth.as_mut_ptr(),target)!=growth.as_mut_ptr()||i32::from(ptr::read_unaligned(growth.as_ptr().add(4)as*const i16))!=target{return;}
 {let Ok(mut issued)=ISSUED.lock()else{return;};if *issued==Some(identity){return;}*issued=Some(identity);}
 // Same original request as MoreBuff: target is absolute; all other fields
 // (including rune payment) are zero. Native level processing owns all growth.
 let mut request=[0i32;9];request[0]=target;
 let dispatch:unsafe extern "system" fn(*const i32)=std::mem::transmute(base+LEVEL_RVA);dispatch(request.as_ptr());
}
pub fn reset(){if let Ok(mut s)=ISSUED.lock(){*s=None;}}

pub const CAP_PATTERN:&str="48 89 5C 24 08 57 48 83 EC 30 48 8B F9 33 DB 48 89 19 48 8B 0D 17 72 DA 02 48 85 C9";

pub const GROW_PATTERN:&str="40 55 53 56 57 41 54 41 56 41 57 48 8B EC 48 81 EC 80 00 00 00 48 8B 05 8C C3 8D 03";

pub const LEVEL_PATTERN:&str="48 89 5C 24 08 48 89 74 24 20 57 48 83 EC 70 48 8B F9 48 83 3D 4E 7C 42 03 00 75 27";

pub unsafe fn clear_reward(p:usize,base:usize)->bool{
 if ISSUED.lock().is_ok_and(|v|v.is_some())&&!acquired(p,base){return false;}reset();true
}

#[cfg(test)]#[path="reward_limiter_tests.rs"]mod tests;
