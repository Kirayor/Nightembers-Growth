//! Source-owned hemorrhage contributions and post-settlement Sage stacks.
use crate::{has_effect,read_ptr,read_i32,native_actor,ACTIVE,BASE};
use std::{ptr,cell::Cell,sync::{Mutex,atomic::{AtomicPtr,AtomicUsize,Ordering}},collections::HashSet};
pub const SAGE:i32=8841600;
pub const STACK:i32=8841601;
pub const BLOOD:i32=8818500;
pub const CUT_RVA:usize=0x503800;
pub const DOT_RVA:usize=0x50be55;
pub const BLOOD_RVA:usize=0x50bd02;
pub const HP_RVA:usize=0x426130;
pub static CUT_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static DOT_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static BLOOD_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static HP_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static BLOOD_NEXT:AtomicUsize=AtomicUsize::new(0);
#[derive(Clone,Copy,Default)]struct Pending{actor:usize,handle:u64,maximum:i32,channels:u8}
thread_local!{static TARGET:Cell<usize>=const{Cell::new(0)};static PENDING:Cell<Pending>=const{Cell::new(Pending{actor:0,handle:0,maximum:0,channels:0})};}
static MARKED:Mutex<Option<HashSet<u64>>>=Mutex::new(None);
static LAST_TARGET:std::sync::atomic::AtomicU64=std::sync::atomic::AtomicU64::new(0);
static LAST_SCOPE:std::sync::atomic::AtomicU64=std::sync::atomic::AtomicU64::new(0);
unsafe fn local(base:usize)->usize{let world=read_ptr(base+crate::WORLD_RVA);if world==0{0}else{read_ptr(world+0x174e8)}}
unsafe fn alive(actor:usize,base:usize)->bool{let s=native_actor::stats(actor);s!=0&&read_i32(s+0x140)>0&&!has_effect(actor,102100,base)}
unsafe fn npc(actor:usize,base:usize)->bool{actor!=0&&read_ptr(actor)!=0&&read_ptr(read_ptr(actor)+0x118)==base+0x3d45c0}
unsafe fn hostile(source:usize,target:usize,base:usize)->bool{let f:unsafe extern "system" fn(usize,usize)->i32=std::mem::transmute(base+0x52c990);f(source,target)!=0}
unsafe fn nodes(actor:usize,mut visit:impl FnMut(usize)){
 let manager=read_ptr(actor+0x190);if manager==0{return;}let mut n=read_ptr(manager+8);
 for _ in 0..65536{if n==0{return;}visit(n);let next=read_ptr(n+0x38);if next==n{return;}n=next;}
}
unsafe fn stacks(actor:usize)->u32{let mut count=0;nodes(actor,|n|{if read_i32(n+8)==STACK&&ptr::read_unaligned((n+0x68)as*const u32)&0x800c0001==0&&ptr::read_unaligned((n+0x4c)as*const f32)>0.{count+=1;}});count.min(20)}
unsafe fn stack_readback(actor:usize)->(u32,f32){
 let(mut count,mut remaining)=(0u32,0f32);
 nodes(actor,|n|{let t=ptr::read_unaligned((n+0x4c)as*const f32);
  if read_i32(n+8)==STACK&&ptr::read_unaligned((n+0x68)as*const u32)&0x800c0001==0&&t.is_finite()&&t>0.{count+=1;remaining=remaining.max(t);}
 });(count.min(20),remaining)
}
pub unsafe fn observe_sage(actor:usize,base:usize,scope:u64)->([u32;3],u64){
 if !has_effect(actor,SAGE,base){return ([0;3],0);}
 if LAST_SCOPE.load(Ordering::Relaxed)!=scope{return ([0,1,0],0);}
 let handle=LAST_TARGET.load(Ordering::Relaxed);if handle==0{return ([0,1,0],0);}
 let target=native_actor::resolve(base,handle);
 if target==0||!crate::spatial_ready(target)||!npc(target,base){return ([0,3,0],handle);}
 if !alive(target,base){return ([0,7,0],handle);}
 let(count,remaining)=stack_readback(target);([count,15,remaining.to_bits()],handle)
}
#[cfg(test)]mod observation_tests{use super::*;
 #[test]fn latest_target_readback_distinguishes_expiry_death_unload_and_new_run(){unsafe{
  use crate::win::*;
  unsafe extern "system" fn has(_:usize,id:i32)->u8{(id==SAGE)as u8}
  unsafe extern "system" fn resolve(world:usize,handle:*const u64)->usize{if read_ptr(world)==*handle as usize{read_ptr(world+8)}else{0}}
  let mem=VirtualAlloc(ptr::null_mut(),0x4000000,MEM_COMMIT|MEM_RESERVE,PAGE_EXECUTE_READWRITE);assert!(!mem.is_null());let base=mem as usize;
  for(rva,fun)in[(crate::HAS_EFFECT_RVA,has as*const()as usize),(0x519140,resolve as*const()as usize)]{
   let mut code=vec![0x48,0xb8];code.extend(fun.to_le_bytes());code.extend([0xff,0xe0]);ptr::copy_nonoverlapping(code.as_ptr(),(base+rva)as*mut u8,code.len());
  }
  let mut actor=vec![0usize;256];let mut modules=[0usize;16];let mut stats=[0usize;64];let mut vt=[0usize;64];let mut node=[0usize;16];let mut manager=[0usize;3];
  vt[0x118/8]=base+0x3d45c0;actor[0]=vt.as_ptr()as usize;actor[0x60/8]=1;actor[0x1b8/8]=modules.as_ptr()as usize;
  modules[0]=stats.as_ptr()as usize;modules[0x68/8]=1;ptr::write_unaligned((stats.as_mut_ptr()as usize+0x140)as*mut i32,100);
  actor[0x190/8]=manager.as_ptr()as usize;manager[1]=node.as_ptr()as usize;
  ptr::write_unaligned((node.as_mut_ptr()as usize+8)as*mut i32,STACK);ptr::write_unaligned((node.as_mut_ptr()as usize+0x4c)as*mut f32,2.5);
  let p=actor.as_ptr()as usize;let mut world=[5usize,p];ptr::write_unaligned((base+crate::WORLD_RVA)as*mut usize,world.as_ptr()as usize);
  LAST_TARGET.store(5,Ordering::Relaxed);LAST_SCOPE.store(8,Ordering::Relaxed);
  assert_eq!(observe_sage(p,base,9),([0,1,0],0));assert_eq!(observe_sage(p,base,8),([1,15,2.5f32.to_bits()],5));
  ptr::write_unaligned((node.as_mut_ptr()as usize+0x4c)as*mut f32,0.);assert_eq!(observe_sage(p,base,8),([0,15,0],5));
  ptr::write_unaligned((stats.as_mut_ptr()as usize+0x140)as*mut i32,0);assert_eq!(observe_sage(p,base,8),([0,7,0],5));
  world[1]=0;assert_eq!(observe_sage(p,base,8),([0,3,0],5));LAST_TARGET.store(0,Ordering::Relaxed);LAST_SCOPE.store(0,Ordering::Relaxed);
  assert_ne!(VirtualFree(mem,0,MEM_RELEASE),0);
 }}
 #[test]fn counts_only_live_sage_nodes_with_native_cap_and_remaining_time(){unsafe{
  let mut actor=vec![0usize;64];let mut manager=[0usize;3];let mut data=vec![[0usize;16];24];
  actor[0x190/8]=manager.as_ptr()as usize;manager[1]=data.as_ptr()as usize;
  for i in 0..24{let p=data[i].as_mut_ptr()as usize;
   ptr::write_unaligned((p+8)as*mut i32,STACK);ptr::write_unaligned((p+0x4c)as*mut f32,9.5);
   data[i][0x38/8]=if i+1<24{data[i+1].as_ptr()as usize}else{0};
  }
  let p=actor.as_ptr()as usize;assert_eq!(stack_readback(p),(20,9.5));
  for i in 2..24{ptr::write_unaligned((data[i].as_mut_ptr()as usize+0x4c)as*mut f32,0.);}
  assert_eq!(stack_readback(p),(2,9.5));ptr::write_unaligned((data[1].as_mut_ptr()as usize+0x68)as*mut u32,1);
  assert_eq!(stack_readback(p),(1,9.5));ptr::write_unaligned((data[0].as_mut_ptr()as usize+8)as*mut i32,123);
  assert_eq!(stack_readback(p),(0,0.));
 }}
}
pub unsafe fn accepted(target:usize,source:usize,before:i32,base:usize){
 if !ACTIVE.load(Ordering::Acquire)||base==0||source==0||target==0||source!=local(base)||source==target||!has_effect(source,SAGE,base)||has_effect(source,crate::reward_cycle_runtime::RESET,base)||!npc(target,base)||!alive(source,base)||!alive(target,base){return;}
 let stats=native_actor::stats(target);if before<=read_i32(stats+0x140)||!hostile(source,target,base){return;}add(target,base);
}
unsafe fn add(target:usize,base:usize){
 LAST_TARGET.store(read_ptr(target+8)as u64,Ordering::Relaxed);
 LAST_SCOPE.store(crate::reward_bridge::current_scope(),Ordering::Relaxed);
 if stacks(target)<20{let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);apply(target,STACK,0);}
 nodes(target,|n|{if read_i32(n+8)==STACK&&ptr::read_unaligned((n+0x68)as*const u32)&0x800c0001==0{ptr::write_unaligned((n+0x4c)as*mut f32,10.);}});
 if let Ok(mut marked)=MARKED.lock(){marked.get_or_insert_with(HashSet::new).insert(read_ptr(target+8)as u64);}
}
pub fn weakened(multiplier:f32,baseline:f32,layers:u32)->f32{
 if layers==0||!multiplier.is_finite()||!baseline.is_finite()||baseline<=0.{return multiplier;}
 ((1.-(1.-f64::from(multiplier)*f64::from(baseline))*(1.-f64::from(layers.min(20))*0.01))/f64::from(baseline))as f32
}
unsafe extern "system" fn cut(manager:usize,out:usize,a3:usize,a4:usize,row:usize,caller:usize)->usize{
 let original:unsafe extern "system" fn(usize,usize,usize,usize,usize)->usize=std::mem::transmute(CUT_ORIGINAL.load(Ordering::Acquire));let result=original(manager,out,a3,a4,row);
 let base=BASE.load(Ordering::Acquire);if !ACTIVE.load(Ordering::Acquire)||base==0||manager==0||out==0{return result;}
 let target=read_ptr(manager+0x10);if !npc(target,base)||!alive(target,base){return result;}let count=stacks(target);if count==0{return result;}
 let mut baseline=[1f32;5];
 if caller==base+0x43a658{
  let vf=read_ptr(read_ptr(target)+0x3d8);if row==0||vf!=base+0x4da660{return result;}
  let f:unsafe extern "system" fn(usize,*mut f32,u8)=std::mem::transmute(vf);f(target,baseline.as_mut_ptr(),ptr::read((row+0x25)as*const u8));
 }
 for (i,b)in baseline.into_iter().enumerate(){let p=(out+i*4)as*mut f32;ptr::write_unaligned(p,weakened(ptr::read_unaligned(p),b,count));}result
}
#[unsafe(naked)]pub unsafe extern "system" fn cut_detour(){core::arch::naked_asm!(
 "mov rax,rsp","sub rsp,0x38","mov r10,[rax+0x28]","mov [rsp+0x20],r10","mov r10,[rax]","mov [rsp+0x28],r10","call {callback}","add rsp,0x38","ret",callback=sym cut);}
pub(crate) struct TargetScope(usize);impl Drop for TargetScope{fn drop(&mut self){TARGET.with(|v|v.set(self.0));}}
pub(crate) unsafe fn collection(manager:usize,maximum:i32)->TargetScope{
 let base=BASE.load(Ordering::Acquire);let actor=if manager!=0{read_ptr(manager+0x10)}else{0};
 let valid=ACTIVE.load(Ordering::Acquire)&&base!=0&&maximum>0&&npc(actor,base)&&alive(actor,base);
 PENDING.with(|v|v.set(if valid{Pending{actor,handle:read_ptr(actor+8)as u64,maximum,channels:0}}else{Pending::default()}));
 TargetScope(TARGET.with(|v|v.replace(actor)))
}

unsafe extern "system" fn blood(node:usize,values:*mut f32){
 let base=BASE.load(Ordering::Acquire);if !ACTIVE.load(Ordering::Acquire)||base==0||node==0||ptr::read_unaligned((node+0x68)as*const u32)&0x800c0007!=4{return;}
 let row=read_ptr(node);if row==0||ptr::read_unaligned((row+0x156)as*const u16)!=6{return;}
 let target=TARGET.with(|v|v.get());let world=read_ptr(base+crate::WORLD_RVA);if target==0||world==0{return;}
 let handle=read_ptr(node+0x70)as u64;let resolve:unsafe extern "system" fn(usize,*const u64)->usize=std::mem::transmute(base+0x518f30);let source=resolve(world,&handle);
 if source==0||source==target||read_ptr(source)==0||read_ptr(read_ptr(source)+0x118)!=base+0x4d2f00||!has_effect(source,BLOOD,base)||has_effect(source,crate::reward_cycle_runtime::RESET,base)||!hostile(source,target,base){return;}
 // Native target multipliers have already been applied; both source terms
 // must be non-negative. Preserve the remaining original sum and rounding.
 if *values>=0.&&*values.add(4)>=0.{*values*=2.;*values.add(4)*=2.;
  if source==local(base){crate::reward_diagnostics::blood_event(true);}
 }
}
unsafe extern "system" fn dot(node:usize,percent:f32,fixed:f32){
 let base=BASE.load(Ordering::Acquire);if !ACTIVE.load(Ordering::Acquire)||base==0||node==0{return;}let source=local(base);
 if source==0||!has_effect(source,SAGE,base)||has_effect(source,crate::reward_cycle_runtime::RESET,base)||read_ptr(node+0x70)!=read_ptr(source+8){return;}
 let row=read_ptr(node);if row==0{return;}PENDING.with(|v|{let mut p=v.get();let contribution=f64::from(fixed)+f64::from(p.maximum)*0.01*f64::from(percent);if p.actor!=0&&contribution.is_finite()&&contribution>0.{p.channels|=if ptr::read((row+0x160)as*const u8)&8==0{1}else{2};v.set(p);}});
}
unsafe extern "system" fn hp(stats:usize,delta:i32,a3:u8,a4:u8,a5:f32,a6:f32,a7:u8,caller:usize)->usize{
 let before=if stats!=0{read_i32(stats+0x140)}else{0};let original:unsafe extern "system" fn(usize,i32,u8,u8,f32,f32,u8)->usize=std::mem::transmute(HP_ORIGINAL.load(Ordering::Acquire));let result=original(stats,delta,a3,a4,a5,a6,a7);
 let base=BASE.load(Ordering::Acquire);let channel=if caller==base+0x431e06{1}else if caller==base+0x431c75{2}else{0};
 if stats!=0&&channel!=0&&ACTIVE.load(Ordering::Acquire)&&base!=0&&before>read_i32(stats+0x140)&&read_i32(stats+0x140)>0{
  let actor=read_ptr(stats+8);let pending=PENDING.with(|v|{let mut p=v.get();if p.actor!=actor||actor==0||read_ptr(actor+8)as u64!=p.handle||p.channels&channel==0{return None;}p.channels&=!channel;v.set(p);Some(actor)});
  if let Some(actor)=pending{accepted(actor,local(base),before,base);}
 }result
}
#[unsafe(naked)]pub unsafe extern "system" fn hp_detour(){core::arch::naked_asm!(
 "mov rax,rsp","sub rsp,0x48","mov r10,[rax+0x28]","mov [rsp+0x20],r10","mov r10,[rax+0x30]","mov [rsp+0x28],r10","mov r10,[rax+0x38]","mov [rsp+0x30],r10","mov r10,[rax]","mov [rsp+0x38],r10","call {callback}","add rsp,0x48","ret",callback=sym hp);}
pub unsafe fn update(actor:usize,base:usize){
 if actor==0{return;}let valid=has_effect(actor,BLOOD,base)&&alive(actor,base)&&!has_effect(actor,crate::reward_cycle_runtime::RESET,base);
 let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);
 if !valid{for id in [8818501,8818502]{if has_effect(actor,id,base){remove(read_ptr(actor+0x190),id);}}return;}
 if !has_effect(actor,8818502,base){apply(actor,8818502,0);apply(actor,8818501,0);}
 else if !has_effect(actor,8818501,base){apply(actor,8818501,0);apply(actor,8818504,0);crate::reward_diagnostics::blood_event(false);}
}
pub unsafe fn clear(base:usize)->bool{
 LAST_TARGET.store(0,Ordering::Relaxed);
 LAST_SCOPE.store(0,Ordering::Relaxed);
 PENDING.with(|v|v.set(Pending::default()));TARGET.with(|v|v.set(0));
 let Ok(mut marked)=MARKED.lock()else{return false;};let Some(marked)=marked.as_mut()else{return true;};let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);
 marked.retain(|h|{let actor=native_actor::resolve(base,*h);if actor==0{return false;}remove(read_ptr(actor+0x190),STACK);stacks(actor)>0});marked.is_empty()
}
#[cfg(test)]mod tests{use super::*;
 #[test]fn combined_resistance_is_proportional_not_percentage_points(){assert!((weakened(0.5,1.,10)-0.55).abs()<1e-6);assert!((weakened(0.5,1.,20)-0.6).abs()<1e-6);assert!((weakened(1.,0.5,20)-1.2).abs()<1e-6);assert_eq!(weakened(0.5,0.,20),0.5);assert_eq!(weakened(0.5,1.,50),weakened(0.5,1.,20));}
}

#[unsafe(naked)]pub unsafe extern "system" fn blood_detour(){core::arch::naked_asm!(
 "mulss xmm6,[rsp+0x30]","mulss xmm7,[rsp+0x30]","pushfq","sub rsp,0xf8","mov [rsp+0x20],rax","mov [rsp+0x28],rcx","mov [rsp+0x30],rdx","mov [rsp+0x38],r8","mov [rsp+0x40],r9","mov [rsp+0x48],r10","mov [rsp+0x50],r11","stmxcsr [rsp+0x58]","movdqu [rsp+0x60],xmm0","movdqu [rsp+0x70],xmm1","movdqu [rsp+0x80],xmm2","movdqu [rsp+0x90],xmm3","movdqu [rsp+0xa0],xmm4","movdqu [rsp+0xb0],xmm5","movdqu [rsp+0xc0],xmm6","movdqu [rsp+0xd0],xmm7","mov rcx,rsi","lea rdx,[rsp+0xc0]","call {callback}","ldmxcsr [rsp+0x58]","mov rax,[rsp+0x20]","mov rcx,[rsp+0x28]","mov rdx,[rsp+0x30]","mov r8,[rsp+0x38]","mov r9,[rsp+0x40]","mov r10,[rsp+0x48]","mov r11,[rsp+0x50]","movdqu xmm0,[rsp+0x60]","movdqu xmm1,[rsp+0x70]","movdqu xmm2,[rsp+0x80]","movdqu xmm3,[rsp+0x90]","movdqu xmm4,[rsp+0xa0]","movdqu xmm5,[rsp+0xb0]","movdqu xmm6,[rsp+0xc0]","movdqu xmm7,[rsp+0xd0]","add rsp,0xf8","popfq","jmp qword ptr [rip+{next}]",callback=sym blood,next=sym BLOOD_NEXT);}

#[unsafe(naked)]pub unsafe extern "system" fn dot_detour(){core::arch::naked_asm!(
 "pushfq","sub rsp,0xf8","mov [rsp+0x20],rax","mov [rsp+0x28],rcx","mov [rsp+0x30],rdx","mov [rsp+0x38],r8","mov [rsp+0x40],r9","mov [rsp+0x48],r10","mov [rsp+0x50],r11","stmxcsr [rsp+0x58]","movdqu [rsp+0x60],xmm0","movdqu [rsp+0x70],xmm1","movdqu [rsp+0x80],xmm2","movdqu [rsp+0x90],xmm3","movdqu [rsp+0xa0],xmm4","movdqu [rsp+0xb0],xmm5","movdqu [rsp+0xc0],xmm6","movdqu [rsp+0xd0],xmm7","mov rcx,rsi","movaps xmm1,xmm6","movaps xmm2,xmm7","call {callback}","ldmxcsr [rsp+0x58]","mov rax,[rsp+0x20]","mov rcx,[rsp+0x28]","mov rdx,[rsp+0x30]","mov r8,[rsp+0x38]","mov r9,[rsp+0x40]","mov r10,[rsp+0x48]","mov r11,[rsp+0x50]","movdqu xmm0,[rsp+0x60]","movdqu xmm1,[rsp+0x70]","movdqu xmm2,[rsp+0x80]","movdqu xmm3,[rsp+0x90]","movdqu xmm4,[rsp+0xa0]","movdqu xmm5,[rsp+0xb0]","movdqu xmm6,[rsp+0xc0]","movdqu xmm7,[rsp+0xd0]","add rsp,0xf8","popfq","jmp qword ptr [rip+{next}]",callback=sym dot,next=sym DOT_ORIGINAL);}

pub const CUT_PATTERN:&str="48 8B C4 4C 89 48 20 4C 89 40 18 48 89 50 10 55 53 56 57 41 54 41 55 41 56 41 57 48 8D 68 A8 48";
pub const DOT_PATTERN:&str="48 8B 06 48 85 C0 0F 84 AB 00 00 00 0F B6 88 C5 03 00 00 F6 80 60 01 00";
pub const BLOOD_PATTERN:&str="F3 0F 59 74 24 30 F3 0F 59 7C 24 30 EB 7E 66 41 3B D8 75 0E F3 0F 59 74";
pub const RESOLVE_RVA:usize=0x518f30;
pub const RESOLVE_PATTERN:&str="48 89 5C 24 18 56 48 83 EC 20 83 3A FF 48 8B DA 48 8B F1 0F 84 CE 00 00";
pub const HOSTILE_RVA:usize=0x52c990;
pub const HOSTILE_PATTERN:&str="40 56 48 83 EC 30 48 8B F2 48 85 C9 74 71 48 85 D2 74 6C 48 3B CA 48 89 5C 24 28 48 8D 54 24 40 48 89 7C 24 20 0F 94 C3 66 C7 44 24 58 01 00 C6";
pub const BASELINE_RVA:usize=0x4da660;
pub const BASELINE_PATTERN:&str="48 89 5C 24 08 57 48 83 EC 20 48 8B 01 41 0F B6 D8 48 8B FA FF 90 A0 01";
#[cfg(test)]#[path="reward_afflictions_tests.rs"]mod native_tests;
