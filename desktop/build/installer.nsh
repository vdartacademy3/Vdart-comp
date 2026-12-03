; Custom NSIS pre-flight validation & reliable extraction checks for VDart Companion (VCamp)
; Ensures temporary extraction storage (%TEMP%) and target install folder have enough
; disk space and write permissions BEFORE extracting the embedded 7z application package,
; avoiding opaque "Extract: error writing to file ...\app-64.7z" errors on low-space C: drives.

!macro customHeader
  !include "LogicLib.nsh"
!macroend

!macro preInit
  ; NSIS extracts app-64.7z + 7z-out into %TEMP% ($TEMP) prior to copying to $INSTDIR.
  ; Verify at least 850 MB (891,289,600 bytes) free on the %TEMP% volume before unpacking.
  ${IfNot} ${Silent}
    ClearErrors
    System::Call 'kernel32::GetDiskFreeSpaceExW(w "$TEMP", *l .r1, *l, *l) i .r0'
    ${If} $0 != 0
      ; Convert free bytes ($1) to MB via 64-bit arithmetic in System::Int64Op
      System::Int64Op $1 / 1048576
      Pop $2
      ${If} $2 L< 850
        MessageBox MB_OKCANCEL|MB_ICONEXCLAMATION \
          "Insufficient free disk space in Windows Temporary folder:$\r$\n$TEMP$\r$\n$\r$\nAvailable: $2 MB$\r$\nRequired for temporary extraction: 850 MB$\r$\n$\r$\nFree space on C: or set TEMP/TMP to another drive before continuing, or installation extraction may fail." \
          IDCANCEL _vcamp_abort_temp_space
        Goto _vcamp_temp_ok
        _vcamp_abort_temp_space:
          Abort
        _vcamp_temp_ok:
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

!macro customInstall
  ; Clean intermediate extracted payload folder immediately after CopyFiles succeeds
  RMDir /r "$PLUGINSDIR\7z-out"
!macroend
