//! Companion equipment uses the existing native personal lottery and receipt queue.
use crate::{ptr,read_ptr,read_i32};
use std::{cell::Cell,sync::Mutex};
#[path="reward_gifts_data.rs"]mod data;
#[derive(Clone,Copy,Default)]struct Capture{base:usize,manager:usize,slot:u8,lot:i32,item:u32,blueprint:u32,attachments:[i32;3],attempted:bool,node:usize}
thread_local!{static CAPTURE:Cell<Capture>=Cell::new(Capture::default());}
static LAST_REJECTED:Mutex<std::collections::BTreeMap<i32,(i32,u32,u8)>>=Mutex::new(std::collections::BTreeMap::new());
fn note_descriptor(expected:i32,lot:i32,item:u32,kind:u8){
 let value=(lot,item,kind);
 let changed=LAST_REJECTED.lock().map(|mut prior|prior.insert(expected,value)!=Some(value)).unwrap_or(false);
 if changed{crate::nlog_info!("Nightembers gift descriptor ignored lot={} source={} item={:x} kind={}",expected,lot,item,kind);}
}
// The native map lottery walks consecutive row IDs. Keep the persisted
// request ID, but invoke its isolated map row so each request rolls one item.
pub const fn native_lot(lot:u32)->i32{(99100000+16*(lot-99043000))as i32}
pub const DROP_APPEARANCE_RVA:usize=0x578b00;
pub const DROP_APPEARANCE_PATTERN:&str="40 53 48 83 EC 20 F6 41 26 01 48 8B D9 74 1A B8 F9 FF 00 00";
pub fn valid(lot:u32,weapon:u32,custom:u32)->bool{
 data::OFFERS.iter().any(|&(l,w,c)|l==lot&&w==weapon&&c==custom)
}
pub fn valid_attachments(ids:[u32;3])->bool{
 let [positive,cost,special]=ids;
 if positive==0{return cost==0&&special==0;}
 (9801000..=9801215).contains(&positive)
  && (cost==0||(9800000..9900000).contains(&cost))
  && (special==0||(cost!=0&&(9800000..9900000).contains(&special)))
}
pub unsafe fn create(manager:usize,d:usize,original:unsafe extern "system" fn(usize,usize)->usize)->Option<usize>{
 let mut scope=CAPTURE.with(Cell::get);
 if scope.manager==0||manager!=scope.manager||d==0{return None;}
 let lot=read_i32(d+0xb8);
 if lot!=scope.lot&&lot!=-1{return None;}
 let flags=ptr::read_unaligned((d+0x58)as*const u32);
 let kind=flags&15;
 if !matches!(kind,1|2){note_descriptor(scope.lot,lot,read_i32(d+8)as u32,kind as u8);return Some(0);}
 let owner=ptr::read_unaligned((d+0xaa)as*const u16);
 let owner_slot=((owner>>7)&3)as u8;
 if (kind==2&&owner_slot!=scope.slot)||(kind==1&&owner_slot!=0&&owner_slot!=scope.slot)||scope.attempted{return Some(0);}
 let encoded=read_i32(d+8)as u32;
 if encoded!=scope.item&&(scope.blueprint==0||encoded!=scope.blueprint){
  note_descriptor(scope.lot,lot,encoded,kind as u8);
  return if lot==scope.lot{Some(0)}else{None};
 }
 scope.attempted=true;CAPTURE.with(|c|c.set(scope));
 // Preserve the actual map lottery's weapon payload, including attached
 // spells. Convert the placement envelope using the ordinary-item path.
 let mut copy=ptr::read_unaligned(d as*const[u64;24]);
 let placement=copy.as_mut_ptr()as usize;
 if scope.attachments[0]!=0{
  // A concrete 72-byte weapon payload contains the definition, skill,
  // three AttachEffect IDs, then the two spells. Do not edit a blueprint-only descriptor.
  if encoded!=scope.item || read_i32(d+0x34)as u32!=scope.blueprint&0x0fffffff{
   note_descriptor(scope.lot,lot,encoded,kind as u8);return Some(0);
  }
  for (i,id) in scope.attachments.into_iter().enumerate(){
   ptr::write_unaligned((placement+0x10+4*i)as*mut i32,if id==0{-1}else{id});
  }
 }
 if kind==2{
  let counter=(read_i32(manager+0x1c)as u32).wrapping_add(1);
  ptr::write_unaligned((manager+0x1c)as*mut u32,counter%0xffffff);
  let uid=read_i32(d+0x5c)as u32;
  ptr::write_unaligned((placement+0x5c)as*mut u32,(uid&0x18000000)|0x20000000|(counter&0x7ffffff));
 }
 ptr::write_unaligned((placement+0x58)as*mut u32,1);
 ptr::write_unaligned((placement+0x60)as*mut u64,u64::MAX);
 ptr::write_unaligned((placement+0x68)as*mut u64,u64::MAX);
 ptr::write_unaligned((placement+0x70)as*mut u32,0);
 ptr::write((placement+0xa9)as*mut u8,0xff);
 // Preserve the lottery grade for equipment and remove latent-menu flags.
 // Ordinary placed items use bit 11 to initialize the native ground FX state.
 ptr::write_unaligned((placement+0xaa)as*mut u16,0x840|(owner&0x0f));
 ptr::write_unaligned((placement+0xac)as*mut i32,-1);
 ptr::write_unaligned((placement+0xb8)as*mut i32,-1);
 ptr::write_unaligned((placement+0xbc)as*mut u32,0);
 // The personal lottery's presentation fields describe its menu. Recompute
 // the native ground appearance for equipment as well as goods.
 let appearance:unsafe extern "system" fn(usize)=std::mem::transmute(scope.base+DROP_APPEARANCE_RVA);
 appearance(placement);
 let node=original(manager,placement);
 scope.node=node;CAPTURE.with(|c|c.set(scope));
 if node!=0{crate::nlog_info!("Nightembers gift created lot={} item={:x} handle={} uid={} grade={} position={:?}",scope.lot,encoded,read_i32(node+0x78),read_i32(node+0x7c),ptr::read_unaligned((node+0xca)as*const u16)&15,ptr::read_unaligned((node+0x98)as*const[f32;3]));}
 Some(node)
}
unsafe fn drop_one(actor:usize,base:usize,lot:u32,item:u32,blueprint:u32,attachments:[i32;3])->Capture{
 let manager=read_ptr(base+crate::ITEMS_RVA);let game=read_ptr(base+crate::GAME_DATA_RVA);
 let data=if game==0{0}else{read_ptr(game+8)};
 let slot=if data==0{0}else{read_i32(data+8).max(1)};
 if manager==0||!(1..=3).contains(&slot)||CAPTURE.with(|c|c.get().manager!=0){return Capture::default();}
 let lot=native_lot(lot);
 CAPTURE.with(|c|c.set(Capture{base,manager,slot:slot as u8,lot,item,blueprint,attachments,..Capture::default()}));
 let spawn:unsafe extern "system" fn(usize,usize,i32,u8,u8,u8,u8,*const f32)->u8=std::mem::transmute(base+crate::SPAWN_RVA);
 let emitted=spawn(manager,actor,lot,1,1,1,0,[0f32;4].as_ptr());
 let result=CAPTURE.with(|c|c.replace(Capture::default()));
 if !result.attempted{note_descriptor(lot,-1,u32::from(emitted),0);}
 result
}
pub unsafe fn ready(actor:usize,base:usize)->bool{
 actor!=0&&crate::spatial_ready(actor)&&read_ptr(base+crate::ITEMS_RVA)!=0&&read_ptr(base+crate::GAME_DATA_RVA)!=0&&CAPTURE.with(|s|s.get().lot==0)
}
pub unsafe fn spawn(actor:usize,base:usize,lot:u32,weapon:u32,custom:u32,attachments:[u32;3])->(u32,[u32;3]){
 if !valid(lot,weapon,custom)||!valid_attachments(attachments){return(crate::reward_bridge::FAILED,[0;3]);}
 let blueprint=0x60000000|custom;
 let result=drop_one(actor,base,lot,weapon,blueprint,attachments.map(|id|id as i32));
 let node=result.node;
 if !result.attempted{return(crate::reward_bridge::PENDING,[0;3]);}
 if node==0{return(crate::reward_bridge::PARTIAL,[0;3]);}
 // The pickup observer reports descriptor+0x5c, copied to node+0x7c.
 // node+0x78 is the list handle used for the menu, not that pickup ID.
 let uid=read_i32(node+0x7c)as u32;let encoded=read_i32(node+0x28)as u32;
 let matches=encoded==weapon||encoded==blueprint;
 let slots_match=attachments[0]==0||ptr::read_unaligned((node+0x30)as*const[i32;3])
       ==attachments.map(|id|if id==0{-1}else{id as i32});
 if uid==0||!matches||!slots_match{return(crate::reward_bridge::PARTIAL,[uid,encoded,custom]);}
 (crate::reward_bridge::APPLIED,[uid,weapon,custom])
}
pub unsafe fn spawn_good(actor:usize,base:usize,lot:u32,good:u32)->(u32,[u32;3]){
 if lot!=crate::reward_instant::STONE_LOT||good!=crate::reward_instant::STONE{return(crate::reward_bridge::FAILED,[0;3]);}
 let result=drop_one(actor,base,lot,0x40000000|good,0,[0;3]);let node=result.node;
 if !result.attempted{return(crate::reward_bridge::PENDING,[0;3]);}
 if node==0{return(crate::reward_bridge::PARTIAL,[0;3]);}
 let uid=read_i32(node+0x78)as u32;let encoded=read_i32(node+0x28)as u32;
 (if uid!=0&&encoded==(0x40000000|good){crate::reward_bridge::APPLIED}else{crate::reward_bridge::PARTIAL},[uid,good,1])
}
#[cfg(test)]
pub fn test_offer()->[u32;3]{
 let (lot,weapon,custom)=data::OFFERS[0];
 [lot,weapon,custom]
}
#[cfg(test)]mod tests{
 use super::*;
 #[test]fn concrete_reward_payload_keeps_the_skill_spells_and_recipe(){
  unsafe extern "system" fn appearance(_:usize){}
  unsafe extern "system" fn allocate(_:usize,d:usize)->usize{
   assert_eq!(read_i32(d+8),33170000);
   assert_eq!(read_i32(d+12),-1);
   assert_eq!(read_i32(d+16),9801046);
   assert_eq!(read_i32(d+20),9880009);
   assert_eq!(read_i32(d+24),9870022);
   assert_eq!(read_i32(d+28),4440);
   assert_eq!(read_i32(d+32),4070);
   assert_eq!(read_i32(d+0x34),99042310);
   0
  }
  unsafe{
   let space=crate::win::VirtualAlloc(ptr::null_mut(),DROP_APPEARANCE_RVA+0x1000,
       crate::win::MEM_COMMIT|crate::win::MEM_RESERVE,crate::win::PAGE_EXECUTE_READWRITE);
   assert!(!space.is_null());
   let base=space as usize;
   let target=base+DROP_APPEARANCE_RVA;
   let jump=[0x48u8,0xb8].into_iter().chain((appearance as *const () as usize).to_le_bytes())
                         .chain([0xff,0xe0]).collect::<Vec<_>>();
   ptr::copy_nonoverlapping(jump.as_ptr(),target as *mut u8,jump.len());
   let mut raw=[0u64;24];let d=raw.as_mut_ptr()as usize;
   ptr::write_unaligned((d+8)as*mut [i32;7],[33170000,-1,-1,-1,-1,4440,4070]);
   ptr::write_unaligned((d+0x34)as*mut i32,99042310);
   ptr::write_unaligned((d+0x58)as*mut u32,1);
   ptr::write_unaligned((d+0xb8)as*mut i32,123);
   let before=raw;
   CAPTURE.with(|cell|cell.set(Capture{base,manager:8,slot:1,lot:123,item:33170000,
    blueprint:0x60000000|99042310,attachments:[9801046,9880009,9870022],..Capture::default()}));
   assert_eq!(create(8,d,allocate),Some(0));
   assert!(CAPTURE.with(|cell|cell.replace(Capture::default())).attempted);
   assert_eq!(raw,before);
   assert_ne!(crate::win::VirtualFree(space,0,crate::win::MEM_RELEASE),0);
  }
 }
 #[test]fn only_verified_companion_and_native_armament_variants_are_accepted(){
  let unique_lots:std::collections::HashSet<_>=data::OFFERS.iter().map(|entry|entry.0).collect();
  assert_eq!(unique_lots.len(),data::OFFERS.len());
  for &(l,w,c)in data::OFFERS{assert!(valid(l,w,c));assert!(!valid(l,w+1,c));assert!(!valid(l,w,c+1));}
  assert!(!valid(0,0,0));
 }
 #[test]fn existing_personal_map_lottery_returns_the_created_uid_without_adding_another_drop(){unsafe{
  use crate::win::*;
  static NODE:std::sync::atomic::AtomicUsize=std::sync::atomic::AtomicUsize::new(0);
  unsafe extern "system" fn allocate(_:usize,d:usize)->usize{
   let node=NODE.load(std::sync::atomic::Ordering::Relaxed);
   ptr::write_unaligned((node+0x28)as*mut i32,read_i32(d+8));
   ptr::write_unaligned((node+0xd8)as*mut i32,read_i32(d+0xb8));
   assert_eq!(read_i32(d+0x58),1);
   assert_eq!(read_i32(d+0xb8),-1);
   assert_eq!(ptr::read((d+0xa9)as*const u8),0xff);
   let stone=read_i32(d+8)as u32==0x40000000|crate::reward_instant::STONE;
   assert_eq!(ptr::read_unaligned((d+0xaa)as*const u16),if stone{0x842}else{0x843});
   assert_eq!(read_i32(d+0x10),6900); // serialized payload survives placement
   node
  }
  unsafe extern "system" fn appearance(d:usize){
   let stone=read_i32(d+8)as u32==0x40000000|crate::reward_instant::STONE;
   let owner=(d+0xaa)as*mut u16;
   ptr::write_unaligned(owner,(ptr::read_unaligned(owner)&!15)|if stone{2}else{3});
  }
  unsafe extern "system" fn native(manager:usize,actor:usize,lot:i32,kind:u8,a:u8,b:u8,c:u8,position:*const f32)->u8{
   assert_ne!(manager,0);assert_eq!((actor,kind,a,b,c),(456,1,1,1,0));assert_eq!(ptr::read(position),0.);
   let expected=if lot==native_lot(crate::reward_instant::STONE_LOT){0x40000000|crate::reward_instant::STONE}else{
    let &(_,weapon,custom)=data::OFFERS.iter().find(|x|native_lot(x.0)==lot).unwrap();
    if custom%2==0{0x60000000|custom}else{weapon}
   };
   let mut created_nodes=0;
   for slot in 1u16..=3{for option in 0u8..3{
    let mut descriptor=[0u64;32];let d=descriptor.as_mut_ptr()as usize;
    ptr::write_unaligned((d+0xb8)as*mut i32,lot);
    ptr::write_unaligned((d+0x58)as*mut u32,0x12);
    ptr::write_unaligned((d+8)as*mut u32,if option==0{expected}else{99});
    ptr::write_unaligned((d+0x10)as*mut i32,6900);
    ptr::write_unaligned((d+0xaa)as*mut u16,(slot<<7)|3);
    ptr::write((d+0xa9)as*mut u8,option);
    let before=descriptor;
    let node=crate::reward_bridge::create(manager,d,allocate).unwrap();
    assert_eq!(descriptor,before);
    if node!=0{assert_eq!((slot,option),(2,0));created_nodes+=1;}
   }}
   assert_eq!(created_nodes,1);1
  }
  let memory=VirtualAlloc(ptr::null_mut(),0x4000000,MEM_COMMIT|MEM_RESERVE,PAGE_EXECUTE_READWRITE);assert!(!memory.is_null());let base=memory as usize;
  let mut game=[0usize;2];let mut data=[0i32;4];data[2]=2;game[1]=data.as_mut_ptr()as usize;
  let mut manager=[0u32;16];
  ptr::write_unaligned((base+crate::ITEMS_RVA)as*mut usize,manager.as_mut_ptr()as usize);ptr::write_unaligned((base+crate::GAME_DATA_RVA)as*mut usize,game.as_ptr()as usize);
  let mut code=vec![0x48,0xb8];code.extend((native as*const()as usize).to_le_bytes());code.extend([0xff,0xe0]);ptr::copy_nonoverlapping(code.as_ptr(),(base+crate::SPAWN_RVA)as*mut u8,code.len());
  let mut code=vec![0x48,0xb8];code.extend((appearance as*const()as usize).to_le_bytes());code.extend([0xff,0xe0]);ptr::copy_nonoverlapping(code.as_ptr(),(base+DROP_APPEARANCE_RVA)as*mut u8,code.len());
  let mut node=[0u32;0x100/4];NODE.store(node.as_mut_ptr()as usize,std::sync::atomic::Ordering::Relaxed);
  for &(lot,weapon,custom)in data::OFFERS{node[0x28/4]=0x60000000|custom;node[0x78/4]=33;node[0x7c/4]=912;
   assert_eq!(spawn(456,base,lot,weapon,custom,[0;3]),(crate::reward_bridge::APPLIED,[912,weapon,custom]));
   assert_eq!(CAPTURE.with(|s|s.get().lot),0);
  }
  assert_eq!(spawn_good(456,base,crate::reward_instant::STONE_LOT,crate::reward_instant::STONE),
      (crate::reward_bridge::APPLIED,[33,crate::reward_instant::STONE,1]));
  node[0x7c/4]=0;let(l,w,c)=data::OFFERS[0];assert_eq!(spawn(456,base,l,w,c,[0;3]).0,crate::reward_bridge::PARTIAL);
  assert_ne!(VirtualFree(memory,0,MEM_RELEASE),0);
 }}
}
