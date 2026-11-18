Unicode True
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"

!ifndef PAYLOAD
  !error "Supply /DPAYLOAD=the verified package directory"
!endif
!ifndef OUTFILE
  !error "Supply /DOUTFILE=the setup executable path"
!endif
!ifndef UNINSTALL_MANIFEST
  !error "Supply /DUNINSTALL_MANIFEST=the generated payload manifest"
!endif

Name "EduLink Classroom Preview"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\EduLink"
InstallDirRegKey HKCU "Software\EduLink\ClassroomPreview" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
VIProductVersion "0.3.9.0"
VIAddVersionKey "ProductName" "EduLink Classroom Preview"
VIAddVersionKey "FileDescription" "EduLink Classroom setup"
VIAddVersionKey "FileVersion" "0.3.9"
VIAddVersionKey "LegalCopyright" "First-party contributions: Ahamed Md Tanvir Niuz; third-party rights retained."

Var TestMode
!define MUI_ICON "edulink.ico"
!define MUI_UNICON "edulink.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Welcome to EduLink"
!define MUI_WELCOMEPAGE_TEXT "Install the EduLink classroom application for this Windows user.$\r$\n$\r$\nIncludes teaching controls, lesson slides and student-device communication. Your credentials and classroom records are stored separately from program files.$\r$\n$\r$\nThis preview requires Microsoft Edge WebView2. Camera uses a separately configured local Python runtime."
!insertmacro MUI_PAGE_WELCOME
!define MUI_PAGE_HEADER_TEXT "Before you install"
!define MUI_LICENSEPAGE_BUTTON "Next >"
!define MUI_LICENSEPAGE_TEXT_BOTTOM "Review the preview limitations above, then click Next. Third-party license terms remain applicable."
!insertmacro MUI_PAGE_LICENSE "INSTALLATION_NOTES.txt"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TEXT "EduLink has been installed.$\r$\n$\r$\nOpen it from the Start menu. On this computer, use the existing project launcher to continue with your original records. A standard installation starts with its own workspace.$\r$\n$\r$\nSee Installed setup guide for configuration."
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "This build requires Windows 10 or Windows 11."
    Abort
  ${EndIf}
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "This build requires 64-bit Windows 10 or Windows 11."
    Abort
  ${EndIf}
  StrCpy $TestMode "0"
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/TESTMODE" $1
  ${IfNot} ${Errors}
    StrCpy $TestMode "1"
  ${EndIf}
FunctionEnd

Section "EduLink application (required)" SecApp
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r "${PAYLOAD}\*"
  File "INSTALLED_SETUP.md"
  File /oname=env.example "env.example"
  File "..\COPYRIGHT.md"
  File "..\THIRD_PARTY_REVIEW.md"
  WriteINIStr "$INSTDIR\edulink-install.ini" "Product" "Id" "EduLink-Classroom-Preview"
  WriteINIStr "$INSTDIR\edulink-install.ini" "Product" "TestMode" "$TestMode"
  WriteUninstaller "$INSTDIR\Uninstall EduLink.exe"
  ${If} $TestMode == "0"
    SetShellVarContext current
    CreateDirectory "$SMPROGRAMS\EduLink"
    CreateShortcut "$SMPROGRAMS\EduLink\EduLink.lnk" "$INSTDIR\EduLink.exe"
    CreateShortcut "$SMPROGRAMS\EduLink\Installed setup guide.lnk" "$INSTDIR\INSTALLED_SETUP.md"
    WriteRegStr HKCU "Software\EduLink\ClassroomPreview" "InstallDir" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EduLinkClassroomPreview" "DisplayName" "EduLink Classroom Preview"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EduLinkClassroomPreview" "DisplayVersion" "0.3.9"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EduLinkClassroomPreview" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EduLinkClassroomPreview" "DisplayIcon" "$INSTDIR\EduLink.exe"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EduLinkClassroomPreview" "UninstallString" '$\"$INSTDIR\Uninstall EduLink.exe$\"'
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EduLinkClassroomPreview" "NoModify" 1
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EduLinkClassroomPreview" "NoRepair" 1
  ${EndIf}
SectionEnd

Section /o "Desktop shortcut" SecDesktop
  ${If} $TestMode == "0"
    SetShellVarContext current
    CreateShortcut "$DESKTOP\EduLink.lnk" "$INSTDIR\EduLink.exe"
  ${EndIf}
SectionEnd

Section "Uninstall"
  ReadINIStr $0 "$INSTDIR\edulink-install.ini" "Product" "Id"
  ${If} $0 != "EduLink-Classroom-Preview"
    MessageBox MB_ICONSTOP "EduLink installation marker is missing. No files were removed."
    Abort
  ${EndIf}
  ReadINIStr $TestMode "$INSTDIR\edulink-install.ini" "Product" "TestMode"
  ; Delete only the exact packaged files, never recursively erase an install folder.
  !include "${UNINSTALL_MANIFEST}"
  Delete "$INSTDIR\INSTALLED_SETUP.md"
  Delete "$INSTDIR\env.example"
  Delete "$INSTDIR\COPYRIGHT.md"
  Delete "$INSTDIR\THIRD_PARTY_REVIEW.md"
  Delete "$INSTDIR\edulink-install.ini"
  Delete "$INSTDIR\Uninstall EduLink.exe"
  ${If} $TestMode == "0"
    SetShellVarContext current
    Delete "$SMPROGRAMS\EduLink\EduLink.lnk"
    Delete "$SMPROGRAMS\EduLink\Installed setup guide.lnk"
    RMDir "$SMPROGRAMS\EduLink"
    Delete "$DESKTOP\EduLink.lnk"
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EduLinkClassroomPreview"
    DeleteRegKey HKCU "Software\EduLink\ClassroomPreview"
  ${EndIf}
  RMDir "$INSTDIR"
  ; Intentionally retain $LOCALAPPDATA\EduLink and any user-added files.
SectionEnd
