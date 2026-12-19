//! Selected MoreBuff spell/weapon upgrades. Parameter and motion identities stay private.
use crate::{ptr,read_ptr,read_i32,has_effect,ACTIVE,BASE};
use std::sync::{Mutex,atomic::{AtomicPtr,Ordering}};
pub const ROOTS:[i32;8]=[8845900,8846000,8846800,8846900,8847000,8847100,8847400,8847500];
pub const BONUS:[i32;8]=[8845901,8846001,8846850,8846950,8847050,0,8847450,8847550];
const BASE_FIELDS:[usize;8]=[0x4c,0x48,0x44,0x48,0x4c,0,0x40,0x4c];
const ADD_FIELDS:[usize;8]=[0x325,0x324,0x323,0x324,0x325,0,0x322,0x325];
// The existing passive receipt owns the grant. This is only its selected native
// variant, retained across helper reloads and reset by the existing scope END.
static CHOSEN:Mutex<[i32;8]>=Mutex::new([0;8]);
pub const LOOKUP_RVA:usize=0x40ec00;
pub const LOOKUP_PATTERN:&str="E8 BB 3A A8 00 44 8B C6 48 8D 54 24 48";
pub const CAST_RVA:usize=0x384800;
pub const CAST_PATTERN:&str="48 89 5C 24 08 44 89 44 24 18 89 54 24 10 55 56 57 41 54 41 55 41 56 41 57 48 8D 6C 24 D9 48 81 EC A0 00 00 00 48 8B F9";
pub const TYPE_RVA:usize=0x456870;
pub const TYPE_PATTERN:&str=crate::MAGIC_ANIM_PATTERN;
pub const TEMP_RVA:usize=0x40ff20;
pub const TEMP_PATTERN:&str="48 89 5C 24 18 56 48 83 EC 20 48 8B 42 08 41 0F B6 F0 48 8B D9 48 85 C0 0F 84 99 00 00 00";
pub static LOOKUP_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static CAST_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static TYPE_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub static TEMP_ORIGINAL:AtomicPtr<u8>=AtomicPtr::new(ptr::null_mut());
pub fn canonical_magic(id:i32)->i32{match id{2006902=>6900,2047200=>4720,2042200=>4220,_=>id}}
pub fn spell_attack(id:i32,kind:i32)->Option<i32>{
 if kind!=1{return None;}
 match id{210690000..=210690002|210690050..=210690052=>Some(6900),20472000|20472005=>Some(4720),_=>None}
}
pub fn echo_magic(magic:i32,bullet:i32)->Option<i32>{
 let candidate=match bullet{
  210690000|210690001|210690006|210690050|210690051|210690056=>2006902,
  210472000|210472050=>2047200,
  210422000|210422050=>2042200,
  _=>return None,
 };
 (magic==-1||magic==candidate).then_some(candidate)
}

pub unsafe fn owns(actor:usize,root:i32,base:usize)->bool{
 let Some(i)=ROOTS.iter().position(|v|*v==root)else{return false;};
 actor!=0&&(has_effect(actor,root,base)||(BONUS[i]!=0&&has_effect(actor,BONUS[i],base))||(i==1&&has_effect(actor,8846002,base)))
}
unsafe fn effective_points(actor:usize,index:usize)->Option<i32>{
 if actor==0||BASE_FIELDS[index]==0{return None;}
 let vt=read_ptr(actor);if vt==0{return None;}let getter=read_ptr(vt+0x190);if getter==0{return None;}
 let get:unsafe extern "system" fn(usize)->usize=std::mem::transmute(getter);
 let data=get(actor);if data==0{return None;}let mut points=i64::from(read_i32(data+BASE_FIELDS[index]));
 let manager=read_ptr(actor+0x190);if manager==0{return None;}let mut node=read_ptr(manager+8);
 let mut seen=std::collections::HashSet::new();
 while node!=0{
  if seen.len()>=0x4000||!seen.insert(node){return None;}
  let row=read_ptr(node);let flags=read_i32(node+0x68)as u32;
  // Match source 517E0: pending bit 1 is included; disabled/dead entries are not.
  if row!=0&&flags&0x800c0001==0{points+=i64::from(ptr::read_unaligned((row+ADD_FIELDS[index])as*const i8));}
  node=read_ptr(node+0x38);
 }
 Some(points.clamp(0,99)as i32)
}
pub unsafe fn ensure(actor:usize,base:usize,root:i32)->bool{
 let Some(i)=ROOTS.iter().position(|v|*v==root)else{return false;};
 let Ok(mut chosen)=CHOSEN.lock()else{return false;};
 let actual=if chosen[i]!=0{chosen[i]}
  else if BONUS[i]!=0&&has_effect(actor,BONUS[i],base){BONUS[i]}
  else if i==1&&has_effect(actor,8846002,base){8846002}
  else if has_effect(actor,root,base){root}
  else if i==5{root}
  else{let Some(points)=effective_points(actor,i)else{return false;};if points<60{BONUS[i]}else if i==1{8846002}else{root}};
 if !has_effect(actor,actual,base){let apply:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);apply(actor,actual,0);}
 if !has_effect(actor,actual,base){return false;}chosen[i]=actual;true
}
pub unsafe fn clear(actor:usize,base:usize)->bool{
 let manager=read_ptr(actor+0x190);if manager==0{return false;}
 let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);
 for id in ROOTS.into_iter().chain(BONUS.into_iter().filter(|v|*v!=0)).chain([8846002,8847001,8847002]){
  if has_effect(actor,id,base){remove(manager,id);if has_effect(actor,id,base){return false;}}
 }
 if let Ok(mut chosen)=CHOSEN.lock(){*chosen=[0;8];true}else{false}
}
unsafe fn local(actor:usize,base:usize)->bool{
 actor!=0&&ACTIVE.load(Ordering::Acquire)&&crate::is_local(actor,base)&&!has_effect(actor,crate::reward_cycle_runtime::RESET,base)
}
unsafe extern "system" fn route(actor:usize,magic:i32)->i32{
 let base=BASE.load(Ordering::Acquire);if !local(actor,base){return magic;}
 match magic{6900 if owns(actor,8845900,base)=>2006902,4720 if owns(actor,8846000,base)=>2047200,4220 if owns(actor,8846900,base)=>2042200,_=>magic}
}
pub unsafe extern "system" fn cast(module:usize,magic:i32,a:u32,b:u32)->usize{
 let original:unsafe extern "system" fn(usize,i32,u32,u32)->usize=std::mem::transmute(CAST_ORIGINAL.load(Ordering::Acquire));
 let actor=if module!=0{read_ptr(module)}else{0};
 let selected=if magic<0&&actor!=0{crate::active_magic(actor)}else{magic};
 let replacement=route(actor,selected);original(module,if replacement!=selected{replacement}else{magic},a,b)
}
pub unsafe extern "system" fn spell_type(module:usize)->u8{
 let original:unsafe extern "system" fn(usize)->u8=std::mem::transmute(TYPE_ORIGINAL.load(Ordering::Acquire));let result=original(module);
 if module==0{return result;}let actor=read_ptr(module+8);let base=BASE.load(Ordering::Acquire);
 if !local(actor,base)||!owns(actor,8845900,base){return result;}
 let modules=read_ptr(actor+0x1b8);
 if modules!=0&&read_ptr(modules+0x60)==module&&crate::active_magic(actor)==6900{139}else{result}
}
pub unsafe fn behavior(actor:usize,native:i32,base:usize)->i32{
 if !local(actor,base){return native;}
 match native{
  301302900|301302902|301302904 if owns(actor,8847100,base)=>native+50,
  300303900|300303903|300303904 if owns(actor,8847400,base)=>native+50,
  _=>native,
 }
}
pub unsafe fn calculated(source:usize,hit:usize,base:usize){
 if hit==0||!local(source,base)||read_i32(hit+0x44)!=1||!(8847410..=8847412).contains(&read_i32(hit+0x40)){return;}
 let damage=read_i32(hit+0x280);if damage>0{ptr::write_unaligned((hit+0x280)as*mut i32,(f64::from(damage)*1.5)as i32);}
}
pub unsafe extern "system" fn temporary(module:usize,descriptor:usize,enabled:u8){
 let original:unsafe extern "system" fn(usize,usize,u8)=std::mem::transmute(TEMP_ORIGINAL.load(Ordering::Acquire));
 if descriptor==0||read_ptr(descriptor+8)==0||read_i32(read_ptr(descriptor+8))!=8847002{original(module,descriptor,enabled);return;}
 let actor=if module!=0{read_ptr(module+0x18)}else{0};let base=BASE.load(Ordering::Acquire);
 if !local(actor,base){return;}
 let stats=crate::native_actor::stats(actor);
 if enabled!=0&&(!owns(actor,8847000,base)||stats==0||crate::native_actor::incapacitated(actor,stats)){return;}
 let mut shadow=ptr::read_unaligned(descriptor as*const[u64;4]);let id=8847001u64;shadow[1]=&id as*const u64 as u64;
 original(module,shadow.as_ptr()as usize,enabled);
}
pub unsafe fn update(actor:usize,base:usize){
 let stats=crate::native_actor::stats(actor);
 if actor!=0&&(!owns(actor,8847000,base)||stats==0||crate::native_actor::incapacitated(actor,stats)){
  let remove:unsafe extern "system" fn(usize,i32)->u8=std::mem::transmute(base+crate::REMOVE_EFFECT_RVA);
  if has_effect(actor,8847001,base){remove(read_ptr(actor+0x190),8847001);}
 }
}
#[unsafe(naked)]pub unsafe extern "system" fn lookup(){core::arch::naked_asm!(
 "pushfq","sub rsp,0xc8","mov [rsp+0x20],rax","mov [rsp+0x28],rcx","mov [rsp+0x30],rdx","mov [rsp+0x38],r8","mov [rsp+0x40],r9","mov [rsp+0x48],r10","mov [rsp+0x50],r11",
 "movdqu [rsp+0x60],xmm0","movdqu [rsp+0x70],xmm1","movdqu [rsp+0x80],xmm2","movdqu [rsp+0x90],xmm3","movdqu [rsp+0xa0],xmm4","movdqu [rsp+0xb0],xmm5",
 "mov rcx,r14","call {route}","mov [rsp+0x30],eax",
 "mov rax,[rsp+0x20]","mov rcx,[rsp+0x28]","mov edx,[rsp+0x30]","mov r8,[rsp+0x38]","mov r9,[rsp+0x40]","mov r10,[rsp+0x48]","mov r11,[rsp+0x50]",
 "movdqu xmm0,[rsp+0x60]","movdqu xmm1,[rsp+0x70]","movdqu xmm2,[rsp+0x80]","movdqu xmm3,[rsp+0x90]","movdqu xmm4,[rsp+0xa0]","movdqu xmm5,[rsp+0xb0]","add rsp,0xc8","popfq","jmp qword ptr [rip+{original}]",route=sym route,original=sym LOOKUP_ORIGINAL);}

#[cfg(test)]#[path="reward_upgrades_native_tests.rs"]mod native_tests;

#[cfg(test)]mod tests{
 use super::*;use std::collections::BTreeSet;
 static PRESENT:Mutex<BTreeSet<i32>>=Mutex::new(BTreeSet::new());
 unsafe extern "system" fn data(actor:usize)->usize{read_ptr(actor+0x5a0)}
 unsafe extern "system" fn has(_:usize,id:i32)->u8{PRESENT.lock().unwrap().contains(&id)as u8}
 unsafe extern "system" fn apply(_:usize,id:i32,_:u8)->u8{PRESENT.lock().unwrap().insert(id);1}
 unsafe extern "system" fn remove(_:usize,id:i32)->u8{PRESENT.lock().unwrap().remove(&id);1}
 #[test]fn exact_spell_aliases_and_private_roots_do_not_reclassify_weapon_attacks(){
  assert_eq!(canonical_magic(2006902),6900);assert_eq!(canonical_magic(6700),6700);
  assert_eq!(spell_attack(20472005,1),Some(4720));assert_eq!(spell_attack(20472005,0),None);
  for id in [8846800,8847410,99045509]{assert_eq!(spell_attack(id,1),None);}
  assert_eq!(echo_magic(2042200,210422000),Some(2042200));assert_eq!(echo_magic(-1,210472050),Some(2047200));
  assert_eq!(echo_magic(2042200,210422001),None);assert_eq!(echo_magic(2006902,210690099),None);
 }
 #[test]fn native_variant_choice_uses_pending_attributes_and_never_rechecks_on_restore(){unsafe{
  use crate::win::*;
  *CHOSEN.lock().unwrap()=[0;8];PRESENT.lock().unwrap().clear();PRESENT.lock().unwrap().insert(77777);
  let memory=VirtualAlloc(ptr::null_mut(),0x600000,MEM_COMMIT|MEM_RESERVE,PAGE_EXECUTE_READWRITE);assert!(!memory.is_null());let base=memory as usize;
  for(rva,f)in[(crate::HAS_EFFECT_RVA,has as*const()as usize),(crate::APPLY_SELF_RVA,apply as*const()as usize),(crate::REMOVE_EFFECT_RVA,remove as*const()as usize)]{
   let mut code=vec![0x48,0xb8];code.extend(f.to_le_bytes());code.extend([0xff,0xe0]);ptr::copy_nonoverlapping(code.as_ptr(),(base+rva)as*mut u8,code.len());
  }
  let mut actor=vec![0usize;0x800/8];let p=actor.as_mut_ptr()as usize;let mut vt=[0usize;64];vt[0x190/8]=data as*const()as usize;actor[0]=vt.as_ptr()as usize;
  let mut stats=[0i32;0x200/4];stats[0x4c/4]=59;stats[0x48/4]=59;actor[0x5a0/8]=stats.as_ptr()as usize;
  let mut manager=[0usize;2];actor[0x190/8]=manager.as_mut_ptr()as usize;
  assert!(ensure(p,base,8845900));assert_eq!(has(0,8845901),1);assert_eq!(has(0,8845900),0);
  let mut node=[0usize;0x80/8];let mut row=[0u8;0x400];row[0x325]=10;node[0]=row.as_ptr()as usize;ptr::write_unaligned((node.as_mut_ptr()as usize+0x68)as*mut u32,2);manager[1]=node.as_ptr()as usize;
  assert_eq!(effective_points(p,0),Some(69));assert!(ensure(p,base,8847000));assert_eq!(has(0,8847000),1);assert_eq!(has(0,8847050),0);
  stats[0x4c/4]=80;remove(0,8845901);assert!(ensure(p,base,8845900));assert_eq!(has(0,8845901),1);
  assert!(ensure(p,base,8846000));assert_eq!(has(0,8846001),1);
  stats[0x48/4]=80;remove(0,8846001);assert!(ensure(p,base,8846000));assert_eq!(has(0,8846001),1);
  ptr::write_unaligned((node.as_mut_ptr()as usize+0x68)as*mut u32,1);stats[0x4c/4]=59;assert_eq!(effective_points(p,0),Some(59));
  assert!(clear(p,base));assert_eq!(*PRESENT.lock().unwrap(),BTreeSet::from([77777]));
  stats[0x48/4]=60;assert!(ensure(p,base,8846000));assert_eq!(has(0,8846002),1);assert_eq!(has(0,8846001),0);assert!(clear(p,base));
  VirtualFree(memory,0,MEM_RELEASE);PRESENT.lock().unwrap().clear();
 }}
}
