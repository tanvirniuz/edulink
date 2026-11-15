# EduLink iPhone companion

A native React Native/Expo teacher-control app, separate from the Windows EXE.
Both use the existing Python API and the same SQLite student/session records on
the laptop. The phone does not run the vision pipeline or contain AI API keys.

## What is implemented

* Authenticated laptop connection; optional iPhone Keychain storage.
* Native student list, registration, profile editing, saved answers, and attendance.
* New-class topic/objectives/material form, prepare, begin, pause, resume, end.
* Teacher attendance controls, existing weekly schedule, readiness checklist.
* Pull-to-refresh, timeouts, request serialization, and connection error handling.

Like Windows Phase 2, BEGIN CLASS records a session. It does not yet start robot
speech. Live camera/device status and teaching orchestration are future phases.

## 1. Laptop API

Continue using `Open EduLink.vbs` for the Windows app. For iPhone access, separately
run `phone_server.py` with the laptop's actual private Wi-Fi IPv4 address. Laptop
and iPhone must share a trusted Wi-Fi network/hotspot. Do not use 127.0.0.1 on the
phone: it would point to the phone itself.

Preferred HTTPS setup (certificate must be valid for the address and trusted by
the phone; the app never disables certificate checks):

```powershell
py phone_server.py --host 192.168.1.25 --cert path/to/server.crt --key path/to/server.key
```

Replace the sample address with your laptop's IP. For an explicitly unencrypted
prototype on trusted Wi-Fi only:

```powershell
py phone_server.py --host 192.168.1.25 --allow-local-http
```

HTTP does **not** encrypt student records or the access key; do not use public
Wi-Fi, router port forwarding, or real sensitive records over this mode. Enable
the matching trusted-Wi-Fi switch on the phone to use it. Native iOS configuration
allows local networking only; arbitrary internet HTTP is not enabled.

The server creates `data/phone_access.key`. Enter its contents in the app's
**Phone access key** field. This is separate from your Groq/OpenAI credential.
All API reads and writes require it. Do not share the key. Stopping the server
disables phone access; rotating its key requires restarting and reconnecting.
Windows Firewall may require you to allow the Python server on your private
network. No firewall rules or network permissions are changed automatically.

Use `--db .build/phone_trial.db` with synthetic participants. Without this option,
the API uses the same `data/edulink.db` as the Windows project launcher.

## 2. Mobile tooling on Windows

Requires Node >=22.13; this computer's system Node 12 is too old. An official
portable Node runtime is available under `.build/mobile-tools`. The helper uses
that version without changing system Node:

```powershell
.\mobile\tools.ps1 install
.\mobile\tools.ps1 test
.\mobile\tools.ps1 check
.\mobile\tools.ps1 export
```

The project pins Expo SDK 58. Its native dependencies must remain SDK-compatible.
The lockfile records the resolved versions. Do not put `.env`, student files, or
Apple signing credentials in this directory. `.easignore` excludes local secrets
and build/test artifacts from mobile cloud uploads.

## 3. iPhone installation and Apple signing

You clarified that you do not currently have a paid Apple Developer membership.
The source and iOS JS bundle can be prepared on Windows, but the signed cloud
device build, TestFlight, and App Store route below require Apple enrollment.
This is not an installable IPA yet. When enrolled, sign in to Expo and authorize
Apple signing yourself. Do not send passwords, 2FA codes, private keys, or
provisioning profiles in chat.

```powershell
.\mobile\tools.ps1 login
.\mobile\tools.ps1 register-device
.\mobile\tools.ps1 build-ios
```

Run these from the project root. The device registration command supplies a link
to register your physical iPhone. The internal preview build creates a signed
device build and supplies its installation link. Complete the Expo project and
Apple team/signing prompts on your computer; change the proposed bundle ID
`com.edulink.teacherprototype` in `app.json` if your team needs a different one.
EAS may ask to initialize/link an Expo project; no project ID is fabricated here.
Cloud service usage is subject to your Expo plan and available build quota.

After installation, open EduLink and enter your laptop API address and phone
access key. Allow local network access when iOS asks. The laptop server must
remain running. Changes on either client are visible after refreshing the other.

For future App Store/TestFlight distribution, use the production profile and
complete Apple distribution requirements. No app has been submitted or published.
Expo Go is not required for this signed internal-build route.

## Verification boundary

Python API/authentication tests and JS transport tests use temporary/synthetic
records. A successful Metro iOS export verifies JS bundling, not native signing,
physical-iPhone installation, network connectivity, or robot behavior. Those last
checks require your account authorization and physical device.

References:

* [Expo iOS device builds](https://docs.expo.dev/tutorial/eas/ios-development-build-for-devices/)
* [Expo internal distribution](https://docs.expo.dev/build/internal-distribution/)
* [Apple local-network transport setting](https://developer.apple.com/documentation/bundleresources/information-property-list/nsapptransportsecurity/nsallowslocalnetworking)
