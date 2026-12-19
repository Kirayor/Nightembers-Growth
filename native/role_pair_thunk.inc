EXTERN nr_role_native_lookup:QWORD
nr_role_pair_thunk PROC
    include role_pair_routes.inc
role_done:
    jmp QWORD PTR [nr_role_native_lookup]
nr_role_pair_thunk ENDP
