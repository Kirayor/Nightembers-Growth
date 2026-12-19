//! Irreversible rewards run once on the existing game-thread receipt queue.
use crate::{ptr,read_ptr,read_i32};
use std::cell::Cell;
pub const STONE_LOT:u32=99043100;
pub const STONE:u32=10101;
pub const RUNE_RVA:usize=0x2098c0;
pub const RUNE_PATTERN:&str="48 89 5C 24 08 57 48 83 EC 20 8B 79 6C 48 8B D9 44 8D 04 17 33 D2 45 85 C0 79 05 44 8B C2 EB 0C B8 FF C9 9A 3B";
pub unsafe fn ready(actor:usize,base:usize)->bool{
 if !crate::reward_gifts::ready(actor,base){return false;}
 let stats=crate::native_actor::stats(actor);
 if stats==0||crate::native_actor::incapacitated(actor,stats)||!crate::has_effect(actor,crate::level_rewards::EXPEDITION,base)||crate::has_effect(actor,crate::reward_cycle_runtime::RESET,base){return false;}
 let modules=read_ptr(actor+0x1b8);let physics=read_ptr(modules+0x68);
 ptr::read_unaligned((physics+0x70)as*const[f32;4]).iter().all(|n|n.is_finite())
}
#[derive(Clone,Copy,Default)]struct Team{manager:usize,lot:i32,slot:u16,count:u32,handles:[u32;3]}
thread_local!{static TEAM:Cell<Team>=const{Cell::new(Team{manager:0,lot:0,slot:0,count:0,handles:[0;3]})};}
pub unsafe fn created(manager:usize,d:usize,original:unsafe extern "system" fn(usize,usize)->usize)->Option<usize>{
 let s=TEAM.with(Cell::get);
 if s.manager==0||s.manager!=manager||d==0||read_i32(d+0xb8)!=s.lot||read_i32(d+0x58)&15!=2||ptr::read_unaligned((d+0xaa)as*const u16)&0x40==0{return None;}
 // Native descriptors and networking remain untouched for all party slots.
 let mine=(ptr::read_unaligned((d+0xaa)as*const u16)>>7)&3==s.slot;
 let node=original(manager,d);
 if mine&&node!=0{TEAM.with(|v|{let mut s=v.get();if let Some(h)=s.handles.get_mut(s.count as usize){*h=read_i32(node+0x78)as u32;}s.count+=1;v.set(s);});}
 Some(node)
}
pub unsafe fn potential(actor:usize,base:usize,lot:i32)->(u32,[u32;3]){
 if !crate::red_envelope::LOTS.contains(&lot){return(crate::reward_bridge::FAILED,[0;3]);}
 let manager=read_ptr(base+crate::ITEMS_RVA);let game=read_ptr(base+crate::GAME_DATA_RVA);let data=if game!=0{read_ptr(game+8)}else{0};
 let slot=if data!=0{read_i32(data+8).max(1)}else{0};if manager==0||!(1..=3).contains(&slot)||TEAM.with(|s|s.get().manager!=0){return(crate::reward_bridge::PENDING,[0;3]);}
 TEAM.with(|s|s.set(Team{manager,lot,slot:slot as u16,..Default::default()}));
 let spawn:unsafe extern "system" fn(usize,usize,i32,u8,u8,u8,u8,*const f32)->u8=std::mem::transmute(base+crate::SPAWN_RVA);
 spawn(manager,actor,lot,0,1,1,0,[0f32;4].as_ptr());let result=TEAM.with(|s|s.replace(Team::default()));
 (if result.count==3&&result.handles.iter().all(|&v|v!=0){crate::reward_bridge::APPLIED}else{crate::reward_bridge::PARTIAL},result.handles)
}
pub unsafe fn runes(actor:usize,base:usize,amount:u32)->(u32,[u32;3]){
 if ![6666,8888,22222,44444,66666].contains(&amount){return(crate::reward_bridge::FAILED,[0;3]);}
 let data=read_ptr(actor+0x5a0);let game=read_ptr(base+crate::GAME_DATA_RVA);
 if data==0||game==0||read_ptr(game+8)!=data{return(crate::reward_bridge::PENDING,[0;3]);}
 let before=read_i32(data+0x6c);if !(0..=999999999).contains(&before){return(crate::reward_bridge::FAILED,[0;3]);}
 let add:unsafe extern "system" fn(usize,i32)->i32=std::mem::transmute(base+RUNE_RVA);let delta=add(data,amount as i32);let after=read_i32(data+0x6c);
 let expected=(i64::from(before)+i64::from(amount)).min(999999999)as i32;
 if after==expected&&delta==after-before{let visual:unsafe extern "system" fn(usize,i32,u8)->u8=std::mem::transmute(base+crate::APPLY_SELF_RVA);visual(actor,99045600,0);}
 (if after==expected&&delta==after-before{crate::reward_bridge::APPLIED}else{crate::reward_bridge::PARTIAL},[before as u32,after as u32,delta as u32])
}
pub unsafe fn stones(actor:usize,base:usize)->(u32,[u32;3]){crate::reward_gifts::spawn_good(actor,base,STONE_LOT,STONE)}
#[repr(C)]struct WeaponRef{id:i32,padding:u32,row:usize,base_id:i32,base_padding:u32,reinforce_id:i32,reinforce_padding:u32,reinforce_row:usize,version:u32,version_padding:u32}
pub unsafe fn one_weapon(actor:usize,base:usize)->bool{
 let data=read_ptr(actor+0x5a0);if data==0{return false;}let mut count=0;
 let lookup:unsafe extern "system" fn(*mut WeaponRef,i32)->usize=std::mem::transmute(base+crate::parry::WEAPON_PARAM_RVA);
 for i in 0..6{let id=read_i32(data+0x30c+4*i);if id<0||id==110000{continue;}
  let mut r=WeaponRef{id:-1,padding:0,row:0,base_id:-1,base_padding:0,reinforce_id:-1,reinforce_padding:0,reinforce_row:0,version:0,version_padding:0};lookup(&mut r,id);
  if r.row==0{return false;}if ptr::read_unaligned((r.row+0x1a6)as*const u16)!=0{count+=1;}
 }
 count==1
}
pub unsafe fn update(actor:usize,base:usize){
 let stats=crate::native_actor::stats(actor);if stats==0{return;}
 let active=crate::has_effect(actor,8861500,base)&&!crate::has_effect(actor,crate::reward_cycle_runtime::RESET,base)&&one_weapon(actor,base);
 crate::maintain_status_effect(actor,stats,8861501,active,base);
}
#[cfg(test)]#[path="reward_instant_native_tests.rs"]mod native_tests;
