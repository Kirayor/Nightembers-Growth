//! One owner for seven game entry patches. Growth observes calls to the original
//! function, after NRMA has prepared its arguments, with the real native stack.
use std::{ptr,sync::{OnceLock,atomic::{AtomicBool,AtomicPtr,Ordering}}};
use crate::hook::PreparedHook;
#[repr(C)]
#[derive(Clone,Copy,Default)]
pub struct Info {
 pub abi:u32,pub rva:u32,pub image:u64,pub original:u64,pub current:u64,
 pub stolen:u32,pub code_size:u32,pub before:[u8;32],pub patch:[u8;32],
}
struct Link {info:Info,slot:&'static AtomicPtr<u8>}
static LINKS:[OnceLock<Link>;7]=[const{OnceLock::new()};7];
static READY:AtomicBool=AtomicBool::new(false);
struct Witness{image:usize,patches:Vec<(usize,Vec<u8>,Vec<u8>)>}
static WITNESS:OnceLock<Witness>=OnceLock::new();
pub unsafe fn remember_image(image:usize,patches:&[(*mut u8,&[u8])])->Result<(),String>{
 let records=patches.iter().map(|(p,b)|(*p as usize-image,std::slice::from_raw_parts(*p,b.len()).to_vec(),b.to_vec())).collect();
 WITNESS.set(Witness{image,patches:records}).map_err(|_|"Original image witness already published".into())
}
// Attest original bytes only while every overlapping installed patch is intact.
// This does not restore code, change a callback or accept unknown external hooks.
#[no_mangle]
pub unsafe extern "system" fn NightembersOriginalBytesMatch(image:u64,rva:u32,expected:*const u8,size:u32)->u32{
 if !READY.load(Ordering::Acquire)||expected.is_null()||size==0||size>64{return 0;}
 let Some(w)=WITNESS.get()else{return 0;};
 let start=rva as usize;let end=start+size as usize;
 if w.image!=image as usize||end>0x7c5d600{return 0;}
 let mut actual=[0u8;64];ptr::copy_nonoverlapping((w.image+start)as*const u8,actual.as_mut_ptr(),size as usize);
 for (offset,before,patch) in &w.patches{
  let last=*offset+patch.len();if *offset>=end||last<=start{continue;}
  if std::slice::from_raw_parts((w.image+offset)as*const u8,patch.len())!=patch{return 0;}
  for at in start.max(*offset)..end.min(last){actual[at-start]=before[at-offset];}
 }
 (actual[..size as usize]==*std::slice::from_raw_parts(expected,size as usize))as u32
}
fn index(rva:usize)->Option<usize>{[0x570410,0x5759e0,0x57ca60,0x57b490,0x3c80a0,0x7e91a0,0x6c16f0].iter().position(|&r|r==rva)}
pub unsafe fn register(image:usize,rva:usize,p:&PreparedHook,slot:&'static AtomicPtr<u8>)->Result<(),String>{
 let Some(i)=index(rva)else{return Ok(());};
 if p.patch.len()>32||p.code.len()>256||p.trampoline.is_null(){return Err("Invalid shared hook relocation".into());}
 let mut info=Info{abi:1,rva:rva as u32,image:image as u64,original:p.trampoline as u64,
  stolen:p.patch.len()as u32,code_size:p.code.len()as u32,..Default::default()};
 ptr::copy_nonoverlapping((image+rva)as*const u8,info.before.as_mut_ptr(),32);
 info.patch[..p.patch.len()].copy_from_slice(&p.patch);
 LINKS[i].set(Link{info,slot}).map_err(|_|"Shared hook already registered".into())
}
pub fn ready(){READY.store(true,Ordering::Release);}
#[no_mangle]
pub unsafe extern "system" fn NightembersSharedHookQuery(rva:u32,out:*mut Info)->u32 {
 if out.is_null()||!READY.load(Ordering::Acquire){return 0;}
 let Some(link)=index(rva as usize).and_then(|i|LINKS[i].get())else{return 0;};
 let mut info=link.info;info.current=link.slot.load(Ordering::Acquire)as u64;
 ptr::write_unaligned(out,info);1
}
#[no_mangle]
pub extern "system" fn NightembersSharedHookSwap(rva:u32,expected:u64,replacement:u64)->u32 {
 if !READY.load(Ordering::Acquire)||replacement==0||expected==0{return 0;}
 let Some(link)=index(rva as usize).and_then(|i|LINKS[i].get())else{return 0;};
 // Only attach an observer to the original, or restore that exact original.
 if expected!=link.info.original&&replacement!=link.info.original{return 0;}
 link.slot.compare_exchange(expected as*mut u8,replacement as*mut u8,Ordering::AcqRel,Ordering::Acquire).is_ok()as u32
}
#[cfg(test)]mod tests {
 use super::*;
 #[test]fn shared_contract_layout_and_exact_seven_sites(){
  assert_eq!(std::mem::size_of::<Info>(),104);assert_eq!(std::mem::offset_of!(Info,before),40);
  assert_eq!(index(0x5759e0),Some(1));assert_eq!(index(0x3c80a0),Some(4));assert_eq!(index(0x575490),None);
  assert_eq!(index(0x7e91a0),Some(5));assert_eq!(index(0x6c16f0),Some(6));
 }
}
