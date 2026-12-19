//! King upgrades the frozen native incarnation; the existing creation journal
//! remains the authority for domain identity and the resulting upgrade event.
use crate::{read_ptr,read_i32,native_actor,BASE,win::*};
use std::{ptr,sync::atomic::Ordering};
#[repr(C)]struct CurrentItems{abi:u32,count:u32,next:u32,done:u32,started:u64,epoch:u64,read_ms:u64,items:[[u64;105];8]}
#[derive(Clone,Copy,Debug,Default,PartialEq)]pub struct Identity{pub epoch:u64,pub creation:u64,pub version:u64,pub key:u64,pub revision:u64,pub handle:u32,pub definition:u32,pub mapped:bool}
#[derive(Clone,Debug)]pub struct Target{pub handle:u32,pub before:u32,pub after:u32,pub identity:Identity,raw:[u8;0x108],started:bool}
#[derive(Clone,Debug)]pub enum Frozen{Skip,Weapon(Target)}
pub const UPDATE_RVA:usize=0x1f3500;
pub const UPDATE_PATTERN:&str="40 53 55 56 57 41 56 48 83 EC 60 45 8B F0 8B FA 44 8B C2 48 8B D9 48 8D 94 24 A8 00 00 00 48 81";
#[cfg(test)]static READER:std::sync::atomic::AtomicUsize=std::sync::atomic::AtomicUsize::new(0);
unsafe fn journal(player:usize,handle:u32)->Option<Identity>{
 let module=GetModuleHandleW("nightembers_runtime_gate.dll\0".encode_utf16().collect::<Vec<_>>().as_ptr());
 let mut address=if module.is_null(){0}else{GetProcAddress(module,b"nr_creation_items_read\0".as_ptr())as usize};
 #[cfg(test)]{let test=READER.load(Ordering::Acquire);if test!=0{address=test;}}
 if address==0{return None;}let f:unsafe extern "system" fn(u32,*mut CurrentItems)->i32=std::mem::transmute(address);let mut start=0;
 for _ in 0..512{
  let mut p:CurrentItems=std::mem::zeroed();if f(start,&mut p)!=1||p.abi!=1||p.count>8{return None;}
  for row in &p.items[..p.count as usize]{let a=row.as_ptr()as usize;
   if read_i32(a+84)as u32!=handle{continue;}
   // The C journal's exact incarnation is checked again against the live
   // object below. Pending phase admission is retained, never invented.
   if read_ptr(a+56)!=player{return None;}
   return Some(Identity{epoch:p.epoch,creation:read_ptr(a+8)as u64,version:read_ptr(a+16)as u64,key:read_ptr(a+64)as u64,revision:read_ptr(a+72)as u64,handle,definition:read_i32(a+92)as u32,mapped:read_i32(a+96)==1&&read_i32(a+104)==1});
  }
  if p.done!=0{return None;}if p.next<=start{return None;}start=p.next;
 }None
}
unsafe fn object(base:usize,handle:u32)->usize{
 if handle&0xf0000000!=0x80000000||handle&0xffff>=4096{return 0;}
 let manager=read_ptr(base+0x3c131c8);if manager==0{return 0;}let entry=read_ptr(manager+8+(handle&0xffff)as usize*8);
 if entry==0||read_ptr(entry)!=base+0x2c32488||read_i32(entry+8)as u32!=handle{0}else{entry}
}
#[repr(C)]struct WeaponRef{id:i32,pad:u32,row:usize,base:i32,pad2:u32,reinforce:i32,pad3:u32,reinforce_row:usize,version:u32,pad4:u32}
unsafe fn route(base:usize,definition:u32)->Option<u32>{
 let lookup:unsafe extern "system" fn(*mut WeaponRef,i32)->usize=std::mem::transmute(base+crate::parry::WEAPON_PARAM_RVA);
 let mut r:WeaponRef=std::mem::zeroed();lookup(&mut r,definition as i32);if r.row==0||r.reinforce_row==0{return None;}
 let rarity=ptr::read((r.row+0x240)as*const u8)as u32;let root=definition/100*100;let delta=definition-root;
 if rarity>3||rarity+delta>3{return None;}let target=root+3-rarity;lookup(&mut r,target as i32);
 (r.row!=0&&r.reinforce_row!=0).then_some(target)
}
pub unsafe fn capture(player:usize,base:usize)->Frozen{
 let Some(w)=crate::arts_hand_weapon(player,1,base)else{return Frozen::Skip;};
 let entry=object(base,w.handle);if entry==0{return Frozen::Skip;}let before=read_i32(entry+12)as u32;
 if before==110000||before>=0x10000000{return Frozen::Skip;}let Some(after)=route(base,before)else{return Frozen::Skip;};
 let mut raw=[0u8;0x108];ptr::copy_nonoverlapping(entry as*const u8,raw.as_mut_ptr(),raw.len());
 // Capture even a not-yet-mapped incarnation, then wait for its existing
 // creation/domain admission. Changing the selected weapon cannot replace it.
 let identity=journal(player,w.handle).unwrap_or(Identity{handle:w.handle,definition:before,..Default::default()});
 Frozen::Weapon(Target{handle:w.handle,before,after,identity,raw,started:false})
}
pub fn values(frozen:&Frozen)->[u32;3]{match frozen{Frozen::Skip=>[0;3],Frozen::Weapon(t)=>[t.handle,t.before,t.after]}}
unsafe fn inventory(player:usize,handle:u32,definition:u32)->Option<(usize,i32)>{
 let data=read_ptr(player+0x5a0);if data==0{return None;}let inv=data+0x1d8;let h=inv+0x1c8;let primary=read_i32(h+0x1c);let alternate=read_i32(h+0xc);
 if primary<0||alternate<0||primary+alternate>4096{return None;}let mut found=None;
 for index in 0..primary+alternate{let p=if index<primary{read_ptr(h+0x40)+index as usize*20}else{read_ptr(h+0x30)+(index-primary)as usize*20};
  if p<0x10000{return None;}if read_i32(p)as u32==handle{if found.is_some()||read_i32(p+4)as u32!=definition||read_i32(p+8)!=1{return None;}found=Some((inv,index));}
 }found
}
fn same_metadata(before:&[u8;0x108],after:&[u8;0x108])->bool{before[..12]==after[..12]&&before[16..]==after[16..]}
pub unsafe fn apply(player:usize,base:usize,frozen:&mut Frozen)->u32{
 let Frozen::Weapon(t)=frozen else{return crate::reward_bridge::APPLIED;};
 if t.before==t.after{return crate::reward_bridge::APPLIED;}
 let entry=object(base,t.handle);if entry==0{return crate::reward_bridge::STALE;}
 let mut raw=[0u8;0x108];ptr::copy_nonoverlapping(entry as*const u8,raw.as_mut_ptr(),raw.len());
 if !same_metadata(&t.raw,&raw){return crate::reward_bridge::STALE;}
 let current=read_i32(entry+12)as u32;
 if current!=t.before&&!(t.started&&current==t.after){return crate::reward_bridge::STALE;}
 let Some(id)=journal(player,t.handle)else{
  // No journal at capture or execution. The full, generation-bearing native
  // handle, unchanged metadata and unique local inventory row still identify
  // the exact weapon. Never use this path for a previously journaled item.
  if t.identity.creation!=0{return crate::reward_bridge::PENDING;}
  if t.started{
   return if current==t.after&&inventory(player,t.handle,t.after).is_some(){crate::reward_bridge::APPLIED}else{crate::reward_bridge::PENDING};
  }
  if route(base,t.before)!=Some(t.after){return crate::reward_bridge::STALE;}
  let Some((inv,index))=inventory(player,t.handle,t.before)else{return crate::reward_bridge::STALE;};
  t.started=true;
  let update:unsafe extern "system" fn(usize,i32,u32)=std::mem::transmute(base+UPDATE_RVA);
  update(inv,index,t.after);
  return apply(player,base,frozen);
 };
 if t.identity.creation!=0&&(id.epoch!=t.identity.epoch||id.creation!=t.identity.creation){return crate::reward_bridge::STALE;}
 if t.identity.creation==0{if current!=t.before{return crate::reward_bridge::STALE;}t.identity=id;}
 if t.started{
  return if current==t.after&&id.definition==t.after&&id.version==t.identity.version+1&&id.key==t.identity.key{crate::reward_bridge::APPLIED}else{crate::reward_bridge::PENDING};
 }
 // Ordinary weapons may have verified native identity without a growth
 // domain item. Retain the same creation/version and native readback checks.
 if id.creation==0||(id.key!=0&&(!id.mapped||id.revision==0)){return crate::reward_bridge::PENDING;}
 if id.definition!=t.before||id.version!=t.identity.version{return crate::reward_bridge::STALE;}
 if route(base,t.before)!=Some(t.after){return crate::reward_bridge::STALE;}
 let Some((inv,index))=inventory(player,t.handle,t.before)else{return crate::reward_bridge::STALE;};t.identity=id;t.started=true;
 let update:unsafe extern "system" fn(usize,i32,u32)=std::mem::transmute(base+UPDATE_RVA);update(inv,index,t.after);
 // The source native path refreshes inventory/equipped slots. The existing
 // 6A1520 observer must confirm this same incarnation/version, not just bytes.
 apply(player,base,frozen)
}
#[cfg(test)]#[path="reward_king_tests.rs"]mod tests;
