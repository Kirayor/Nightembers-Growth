option casemap:none
EXTERN nr_entry_callback:PROC
EXTERN nr_trampoline:QWORD
EXTERN nr_return_trampoline:QWORD
EXTERN nr_return_callback:PROC
EXTERN nr_thunk_active:DWORD
EXTERN nr_lineage_entry_callback:PROC
EXTERN nr_lineage_return_callback:PROC
EXTERN nr_lineage_trampolines:QWORD
EXTERN nr_lineage_return_trampolines:QWORD
.code
nr_entry_thunk PROC
    pushfq
    lock inc dword ptr [nr_thunk_active]
    push rax
    push rcx
    push rdx
    push r8
    push r9
    push r10
    push r11
    sub rsp, 98h
    movdqu xmmword ptr [rsp+30h], xmm0
    movdqu xmmword ptr [rsp+40h], xmm1
    movdqu xmmword ptr [rsp+50h], xmm2
    movdqu xmmword ptr [rsp+60h], xmm3
    movdqu xmmword ptr [rsp+70h], xmm4
    movdqu xmmword ptr [rsp+80h], xmm5
    lea rax, [rsp+0D8h]
    mov qword ptr [rsp+20h], rax
    call nr_entry_callback
    movdqu xmm0, xmmword ptr [rsp+30h]
    movdqu xmm1, xmmword ptr [rsp+40h]
    movdqu xmm2, xmmword ptr [rsp+50h]
    movdqu xmm3, xmmword ptr [rsp+60h]
    movdqu xmm4, xmmword ptr [rsp+70h]
    movdqu xmm5, xmmword ptr [rsp+80h]
    add rsp, 98h
    pop r11
    pop r10
    pop r9
    pop r8
    pop rdx
    pop rcx
    pop rax
    lock dec dword ptr [nr_thunk_active]
    popfq
    jmp qword ptr [nr_trampoline]
nr_entry_thunk ENDP
nr_return_thunk PROC
    pushfq
    lock inc dword ptr [nr_thunk_active]
    push rax
    push rcx
    push rdx
    push r8
    push r9
    push r10
    push r11
    sub rsp, 0A0h
    movdqu xmmword ptr [rsp+30h], xmm0
    movdqu xmmword ptr [rsp+40h], xmm1
    movdqu xmmword ptr [rsp+50h], xmm2
    movdqu xmmword ptr [rsp+60h], xmm3
    movdqu xmmword ptr [rsp+70h], xmm4
    movdqu xmmword ptr [rsp+80h], xmm5
    mov rcx, qword ptr [rsp+0D0h]
    lea rdx, [rsp+0E0h]
    call nr_return_callback
    movdqu xmm0, xmmword ptr [rsp+30h]
    movdqu xmm1, xmmword ptr [rsp+40h]
    movdqu xmm2, xmmword ptr [rsp+50h]
    movdqu xmm3, xmmword ptr [rsp+60h]
    movdqu xmm4, xmmword ptr [rsp+70h]
    movdqu xmm5, xmmword ptr [rsp+80h]
    add rsp, 0A0h
    pop r11
    pop r10
    pop r9
    pop r8
    pop rdx
    pop rcx
    pop rax
    lock dec dword ptr [nr_thunk_active]
    popfq
    jmp qword ptr [nr_return_trampoline]
nr_return_thunk ENDP

; Fixed site thunks. Copy is entered after three original pushes (RSP bias
; 24), so its entry reserve differs by 8 to retain Windows x64 alignment.
LINEAGE_ENTRY MACRO procname:req, slot:req, reserve:req
procname PROC
    pushfq
    lock inc dword ptr [nr_thunk_active]
    push rax
    push rcx
    push rdx
    push r8
    push r9
    push r10
    push r11
    sub rsp, reserve
    movdqu xmmword ptr [rsp+30h], xmm0
    movdqu xmmword ptr [rsp+40h], xmm1
    movdqu xmmword ptr [rsp+50h], xmm2
    movdqu xmmword ptr [rsp+60h], xmm3
    movdqu xmmword ptr [rsp+70h], xmm4
    movdqu xmmword ptr [rsp+80h], xmm5
    lea rax, [rsp+reserve+40h]
    mov qword ptr [rsp+20h], rax
    mov dword ptr [rsp+28h], slot
    call nr_lineage_entry_callback
    movdqu xmm0, xmmword ptr [rsp+30h]
    movdqu xmm1, xmmword ptr [rsp+40h]
    movdqu xmm2, xmmword ptr [rsp+50h]
    movdqu xmm3, xmmword ptr [rsp+60h]
    movdqu xmm4, xmmword ptr [rsp+70h]
    movdqu xmm5, xmmword ptr [rsp+80h]
    add rsp, reserve
    pop r11
    pop r10
    pop r9
    pop r8
    pop rdx
    pop rcx
    pop rax
    lock dec dword ptr [nr_thunk_active]
    popfq
    jmp qword ptr [nr_lineage_trampolines+slot*8]
procname ENDP
ENDM
LINEAGE_RETURN MACRO procname:req, slot:req, reserve:req
procname PROC
    pushfq
    lock inc dword ptr [nr_thunk_active]
    push rax
    push rcx
    push rdx
    push r8
    push r9
    push r10
    push r11
    sub rsp, reserve
    movdqu xmmword ptr [rsp+30h], xmm0
    movdqu xmmword ptr [rsp+40h], xmm1
    movdqu xmmword ptr [rsp+50h], xmm2
    movdqu xmmword ptr [rsp+60h], xmm3
    movdqu xmmword ptr [rsp+70h], xmm4
    movdqu xmmword ptr [rsp+80h], xmm5
    mov rcx, qword ptr [rsp+reserve+30h]
    lea rdx, [rsp+reserve+40h]
    mov r8d, slot
    mov r9d, dword ptr [rsp+30h]
    call nr_lineage_return_callback
    movdqu xmm0, xmmword ptr [rsp+30h]
    movdqu xmm1, xmmword ptr [rsp+40h]
    movdqu xmm2, xmmword ptr [rsp+50h]
    movdqu xmm3, xmmword ptr [rsp+60h]
    movdqu xmm4, xmmword ptr [rsp+70h]
    movdqu xmm5, xmmword ptr [rsp+80h]
    add rsp, reserve
    pop r11
    pop r10
    pop r9
    pop r8
    pop rdx
    pop rcx
    pop rax
    lock dec dword ptr [nr_thunk_active]
    popfq
    jmp qword ptr [nr_lineage_return_trampolines+slot*8]
procname ENDP
ENDM
LINEAGE_ENTRY nr_lineage_entry_0,0,98h
LINEAGE_ENTRY nr_lineage_entry_1,1,98h
LINEAGE_ENTRY nr_lineage_entry_2,2,90h
LINEAGE_ENTRY nr_lineage_entry_3,3,98h
LINEAGE_ENTRY nr_lineage_entry_4,4,98h
LINEAGE_ENTRY nr_lineage_entry_5,5,98h
LINEAGE_ENTRY nr_lineage_entry_6,6,98h
LINEAGE_ENTRY nr_lineage_entry_7,7,98h
LINEAGE_ENTRY nr_lineage_entry_8,8,98h
LINEAGE_ENTRY nr_lineage_entry_9,9,98h
LINEAGE_ENTRY nr_lineage_entry_10,10,98h
LINEAGE_ENTRY nr_lineage_entry_11,11,98h
LINEAGE_ENTRY nr_lineage_entry_12,12,98h
LINEAGE_ENTRY nr_lineage_entry_13,13,98h
LINEAGE_ENTRY nr_lineage_entry_14,14,98h
LINEAGE_ENTRY nr_lineage_entry_15,15,98h
LINEAGE_ENTRY nr_lineage_entry_16,16,98h
LINEAGE_ENTRY nr_lineage_entry_17,17,98h
LINEAGE_ENTRY nr_lineage_entry_18,18,98h
LINEAGE_ENTRY nr_lineage_entry_19,19,98h
LINEAGE_RETURN nr_lineage_return_0,0,0A0h
LINEAGE_RETURN nr_lineage_return_1,1,0A0h
LINEAGE_RETURN nr_lineage_return_2,2,0A0h
LINEAGE_RETURN nr_lineage_return_3,3,0A0h
LINEAGE_RETURN nr_lineage_return_4,4,98h
LINEAGE_RETURN nr_lineage_return_5,5,0A0h
LINEAGE_RETURN nr_lineage_return_6,6,0A0h
LINEAGE_RETURN nr_lineage_return_7,7,0A0h
LINEAGE_RETURN nr_lineage_return_8,8,0A0h
LINEAGE_RETURN nr_lineage_return_9,9,0A0h
LINEAGE_RETURN nr_lineage_return_10,10,98h
LINEAGE_RETURN nr_lineage_return_11,11,0A0h
LINEAGE_RETURN nr_lineage_return_12,12,0A0h
LINEAGE_RETURN nr_lineage_return_13,13,0A0h
LINEAGE_RETURN nr_lineage_return_14,14,0A0h
LINEAGE_RETURN nr_lineage_return_15,15,0A0h
LINEAGE_RETURN nr_lineage_return_16,16,0A0h
LINEAGE_RETURN nr_lineage_return_17,17,0A0h
LINEAGE_RETURN nr_lineage_return_18,18,0A0h
LINEAGE_RETURN nr_lineage_return_19,19,0A0h
include role_pair_thunk.inc
END
