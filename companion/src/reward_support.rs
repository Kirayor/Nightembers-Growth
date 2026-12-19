//! MoreBuff rescue, self rescue, element rotation and six-slot weapon census.
use crate::{has_effect,read_ptr,read_i32,native_actor};
use std::{ptr,cell::RefCell,sync::{Mutex,atomic::{AtomicPtr,Ordering}}};
pub const OWNERS:[i32;6]=[8821700,8821800,8821900,8822000,8817200,8841000];
pub const RESCUE_RVA:usize=0x66df81;
pub const RESCUE_PATTERN:&str="F3 0F 10 8F 14 07 00 00 F3 0F 5C C8 F3 0F 11 8C 24 B0 00 00 00";
pub const RESCUE_ENTRY_RVA:usize=0x66dec0;
pub const RESCUE_ENTRY_PATTERN:&str="48 8B C4 48 89 58 10 48 89 68 20 56 57 41 56 48 81 EC 90 00 00 00";
pub const REGROW_RVA:usize=0x675117;
pub const REGROW_PATTERN:&str="F3 0F 58 83 14 07 00 00 F3 0F 11 45 7F 0F 2F F8";
pub static RESCUE_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static REGROW_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
#[derive(Default)]struct SelfClock{actor:usize,handle:u64,points:i32,time:f64}
impl SelfClock{fn tick(&mut self,actor:usize,handle:u64,points:i32,dt:f32)->bool{
 if actor!=self.actor||handle!=self.handle||points!=self.points{*self=Self{actor,handle,points,time:0.};}
 if points<=0||!dt.is_finite()||dt<=0.||dt>1.{self.time=0.;return false;}
 self.time+=f64::from(dt);if self.time+1e-7<1.{return false;}self.time=0.;true
}}
static SELF_CLOCK:Mutex<SelfClock>=Mutex::new(SelfClock{actor:0,handle:0,points:0,time:0.});
#[derive(Clone,Copy)]struct SelfRequest{actor:usize,points:i32,used:bool}
thread_local!{static SELF_REQUEST:RefCell<Option<SelfRequest>>=const{RefCell::new(None)};static ATTACKS:RefCell<Vec<Option<(usize,[f32;5])>>>=const{RefCell::new(Vec::new())};}
pub fn aid_rate(blue:bool,purple:bool)->f32{if purple{1.2}else if blue{1.15}else{1.}}
pub unsafe fn rescue_amount(source:usize,target:usize,amount:f32,base:usize)->f32{
 if source==0||target==0||source==target||!amount.is_finite()||amount<=0.||!crate::is_local(source,base)||!crate::ambulance::party_member(target,base)||ptr::read((target+0x710)as*const u8)!=1{return amount;}
 let rate=aid_rate(has_effect(source,8821700,base),has_effect(source,8821800,base));let next=amount*rate;
 if next.is_finite(){next}else{amount}
}
unsafe extern "system" fn rescue(target:usize,source:usize,amount:f32,integer:*mut i32)->f32{
 if !crate::ACTIVE.load(Ordering::Acquire){return amount;}
 let request=SELF_REQUEST.with(|v|{let mut value=v.borrow_mut();let r=value.as_mut()?;if source!=0||r.actor!=target||r.used||!(1..=3).contains(&r.points){return None;}r.used=true;Some(r.points)});
 if let Some(points)=request{if !integer.is_null(){ptr::write(integer,points);}return points as f32;}
 rescue_amount(source,target,amount,crate::BASE.load(Ordering::Acquire))
}
pub unsafe fn self_points(actor:usize,base:usize)->i32{
 if actor==0||!crate::is_local(actor,base)||has_effect(actor,crate::reward_cycle_runtime::RESET,base)||ptr::read((actor+0x710)as*const u8)!=1||ptr::read((actor+0x1f9)as*const u8)&8!=0{return 0;}
 if has_effect(actor,8822000,base){2}else{i32::from(has_effect(actor,8821900,base))}
}
unsafe extern "system" fn regrowth(actor:usize,amount:f32)->f32{
 if crate::ACTIVE.load(Ordering::Acquire)&&self_points(actor,crate::BASE.load(Ordering::Acquire))>0{0.}else{amount}
}
pub unsafe fn update(actor:usize,base:usize,dt:f32){
 element(actor,base);
 let points=self_points(actor,base);let handle=if actor!=0{read_ptr(actor+8)as u64}else{0};
 let due=SELF_CLOCK.lock().is_ok_and(|mut c|c.tick(actor,handle,points,dt));
 if !due||points==0||ptr::read_unaligned((actor+0x714)as*const f32)<=0.{return;}
 let previous=SELF_REQUEST.with(|v|v.replace(Some(SelfRequest{actor,points,used:false})));
 let mut hit=[0u64;0x2d0/8];ptr::write_unaligned((hit.as_mut_ptr()as usize+0x258)as*mut f32,1.);
 let submit:unsafe extern "system" fn(usize,usize,usize)=std::mem::transmute(base+RESCUE_ENTRY_RVA);
 // Source's null-source native settlement owns resurrection, the 3.5s wait
 // reset and death-countdown consequences. Never write +714/+710 directly.
 submit(actor,0,hit.as_ptr()as usize);
 SELF_REQUEST.with(|v|{v.replace(previous);});
}
unsafe fn set(actor:usize,base:usize,id:i32,on:bool){
 let present=has_effect(actor,id,base);
 if on&&!present{let f:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);f(actor,id,0);}
 else if !on&&present{let f:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);f(read_ptr(actor+0x190),id);}
}
pub unsafe fn element(actor:usize,base:usize){
 if actor==0{return;}let owned=has_effect(actor,8817200,base)&&!has_effect(actor,crate::reward_cycle_runtime::RESET,base);
 if !owned{for id in (8817201..=8817203).chain(8817210..=8817229){set(actor,base,id,false);}return;}
 let stats=native_actor::stats(actor);if stats==0||native_actor::incapacitated(actor,stats){return;}
 let stage=(0..10).filter(|i|has_effect(actor,8817210+i,base)).last();
 let Some(stage)=stage else{
  for id in (8817201..=8817203).chain(8817220..=8817229){set(actor,base,id,false);}
  set(actor,base,8817210,true);set(actor,base,8817220,true);set(actor,base,8817201,true);return;
 };
 if has_effect(actor,8817203,base){
  if has_effect(actor,8817202,base){return;}
  set(actor,base,8817203,false);set(actor,base,8817220+stage,true);set(actor,base,8817201,true);return;
 }
 if !has_effect(actor,8817201,base){
  for id in 8817210..=8817229{set(actor,base,id,false);}
  set(actor,base,8817210+(stage+1)%10,true);set(actor,base,8817203,true);set(actor,base,8817202,true);
 }
}
#[repr(C)]struct WeaponRef{id:i32,padding:u32,row:usize,base_id:i32,base_padding:u32,reinforce_id:i32,reinforce_padding:u32,reinforce_row:usize,version:u32,version_padding:u32}
pub fn categories(values:[Option<u16>;6])->usize{let mut unique=Vec::new();for value in values.into_iter().flatten(){if value!=0&&!unique.contains(&value){unique.push(value);}}unique.len()}
unsafe fn weapon_category(handle:u32,base:usize)->Option<u16>{
 if handle==0||handle==u32::MAX||(handle>>28)&7!=0{return None;}
 let init:unsafe extern "system" fn(*mut u64,*const u32)->usize=std::mem::transmute(base+crate::ARTS_REF_RVA);
 let release:unsafe extern "system" fn(*mut u64)=std::mem::transmute(base+0x6a1d90);
 let mut r=[0u64;3];init(r.as_mut_ptr(),&handle);let entry=r[1]as usize;
 let id=if entry!=0&&read_i32(entry+8)as u32==handle{Some(read_i32(r.as_ptr()as usize+0x10))}else{None};release(r.as_mut_ptr());let id=id.filter(|id|*id>0)?;
 let mut reference=WeaponRef{id:-1,padding:0,row:0,base_id:-1,base_padding:0,reinforce_id:-1,reinforce_padding:0,reinforce_row:0,version:0,version_padding:0};
 let lookup:unsafe extern "system" fn(*mut WeaponRef,i32)->usize=std::mem::transmute(base+crate::parry::WEAPON_PARAM_RVA);lookup(&mut reference,id);
 (reference.row!=0).then(||ptr::read_unaligned((reference.row+0x1a6)as*const u16))
}
pub unsafe fn enter(source:usize,hit:usize,base:usize){
 let changed=if crate::ACTIVE.load(Ordering::Acquire)&&source!=0&&hit!=0&&!ATTACKS.with(|v|v.borrow().iter().flatten().any(|(p,_)|*p==hit))&&crate::is_local(source,base)&&(has_effect(source,8841000,base)||has_effect(source,8862000,base))&&!has_effect(source,crate::reward_cycle_runtime::RESET,base){
  let equip=read_ptr(source+0x670);let n=if equip!=0&&has_effect(source,8841000,base){categories(std::array::from_fn(|i|weapon_category(read_i32(equip+0x1c+4*i)as u32,base)))}else{0};
  let armor=crate::reward_contact::armor(source,hit,base);
  if n>0||armor>0.{let old=ptr::read_unaligned(hit as*const[f32;5]);if old.iter().all(|v|v.is_finite()){
   let mut next=old.map(|v|v*(1.+0.03*n as f32));next[0]+=armor;ptr::write_unaligned(hit as*mut[f32;5],next);Some((hit,old))
  }else{None}}else{None}
 }else{None};
 ATTACKS.with(|v|v.borrow_mut().push(changed));
}
pub unsafe fn leave(){ATTACKS.with(|v|{if let Some(Some((hit,old)))=v.borrow_mut().pop(){ptr::write_unaligned(hit as*mut[f32;5],old);}});}
pub fn reset(){if let Ok(mut c)=SELF_CLOCK.lock(){*c=SelfClock::default();}}
#[unsafe(naked)]pub unsafe extern "system" fn rescue_detour(){core::arch::naked_asm!(
 "pushfq","sub rsp,0xc8","mov [rsp+0x20],rax","mov [rsp+0x28],rcx","mov [rsp+0x30],rdx","mov [rsp+0x38],r8","mov [rsp+0x40],r9","mov [rsp+0x48],r10","mov [rsp+0x50],r11","mov [rsp+0x58],ebx",
 "movdqu [rsp+0x60],xmm0","movdqu [rsp+0x70],xmm1","movdqu [rsp+0x80],xmm2","movdqu [rsp+0x90],xmm3","movdqu [rsp+0xa0],xmm4","movdqu [rsp+0xb0],xmm5",
 "mov rcx,rdi","mov rdx,rsi","movaps xmm2,xmm0","lea r9,[rsp+0x58]","call {callback}","movss [rsp+0x60],xmm0","mov ebx,[rsp+0x58]",
 "mov rax,[rsp+0x20]","mov rcx,[rsp+0x28]","mov rdx,[rsp+0x30]","mov r8,[rsp+0x38]","mov r9,[rsp+0x40]","mov r10,[rsp+0x48]","mov r11,[rsp+0x50]",
 "movdqu xmm0,[rsp+0x60]","movdqu xmm1,[rsp+0x70]","movdqu xmm2,[rsp+0x80]","movdqu xmm3,[rsp+0x90]","movdqu xmm4,[rsp+0xa0]","movdqu xmm5,[rsp+0xb0]","add rsp,0xc8","popfq","jmp qword ptr [rip+{original}]",callback=sym rescue,original=sym RESCUE_ORIGINAL);}
#[unsafe(naked)]pub unsafe extern "system" fn regrow_detour(){core::arch::naked_asm!(
 "pushfq","sub rsp,0xc8","mov [rsp+0x20],rax","mov [rsp+0x28],rcx","mov [rsp+0x30],rdx","mov [rsp+0x38],r8","mov [rsp+0x40],r9","mov [rsp+0x48],r10","mov [rsp+0x50],r11",
 "movdqu [rsp+0x60],xmm0","movdqu [rsp+0x70],xmm1","movdqu [rsp+0x80],xmm2","movdqu [rsp+0x90],xmm3","movdqu [rsp+0xa0],xmm4","movdqu [rsp+0xb0],xmm5",
 "mov rcx,rbx","movaps xmm1,xmm0","call {callback}","movss [rsp+0x60],xmm0",
 "mov rax,[rsp+0x20]","mov rcx,[rsp+0x28]","mov rdx,[rsp+0x30]","mov r8,[rsp+0x38]","mov r9,[rsp+0x40]","mov r10,[rsp+0x48]","mov r11,[rsp+0x50]",
 "movdqu xmm0,[rsp+0x60]","movdqu xmm1,[rsp+0x70]","movdqu xmm2,[rsp+0x80]","movdqu xmm3,[rsp+0x90]","movdqu xmm4,[rsp+0xa0]","movdqu xmm5,[rsp+0xb0]","add rsp,0xc8","popfq","jmp qword ptr [rip+{original}]",callback=sym regrowth,original=sym REGROW_ORIGINAL);}
#[cfg(test)]mod tests{use super::*;
 #[test]fn aid_uses_highest_and_self_clock_requires_full_second(){assert!((aid_rate(true,true)-1.2).abs()<1e-6);let mut c=SelfClock::default();assert!(!c.tick(1,2,3,0.5));assert!(c.tick(1,2,3,0.5));assert!(!c.tick(1,2,0,0.9));assert!(!c.tick(1,2,3,0.5));assert!(c.tick(1,2,3,0.5));assert!(!c.tick(2,3,3,0.5));}
 #[test]fn six_slots_deduplicate_native_classes_but_keep_shield_classes(){assert_eq!(categories([Some(3),Some(3),Some(5),Some(65),Some(67),None]),4);assert_eq!(categories([None;6]),0);assert_eq!(categories([Some(0);6]),0);}
}
#[cfg(test)]#[path="reward_support_native_tests.rs"]mod native_tests;
