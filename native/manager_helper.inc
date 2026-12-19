extern int nr_first_configure(const wchar_t *root);
/* Called on the bootstrap worker only, after the ME3 initializer. */
static void manager_start(HMODULE owner) {
    static wchar_t dir[32768],exe[32768],cmd[32768];
    wchar_t *cut;
    DWORD len=GetModuleFileNameW(owner,dir,32768);
    STARTUPINFOW si={0}; PROCESS_INFORMATION pi={0};
    if(!len || len>=32000 || !(cut=wcsrchr(dir,L'\\')))goto bad;
    *cut=0;
    if(!(cut=wcsrchr(dir,L'\\')) || _wcsicmp(cut+1,L"dll"))goto bad;
    *cut=0;
    startup_log("growth_drop_percent",nr_first_configure(dir));
    wcscat_s(dir,32768,L"\\runtime");
    if(swprintf_s(exe,32768,L"%ls\\python\\python.exe",dir)<0 ||
       swprintf_s(cmd,32768,L"\"%ls\" -I -B \"%ls\\manager_helper.py\" %lu",exe,dir,
           GetCurrentProcessId())<0)goto bad;
    si.cb=sizeof(si);
    if(!CreateProcessW(exe,cmd,NULL,NULL,FALSE,CREATE_NO_WINDOW,NULL,dir,&si,&pi)){
        startup_log("manager_helper_failed",(int)GetLastError());return;
    }
    startup_log("manager_rc1_helper_pid",(int)pi.dwProcessId);
    startup_log("dual_first_placement_v1",1);
    CloseHandle(pi.hThread);CloseHandle(pi.hProcess);return;
bad:
    startup_log("manager_layout_invalid",1);
}
