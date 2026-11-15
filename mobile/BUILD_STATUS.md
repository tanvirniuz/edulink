# EduLink companion build status

## Verified locally

* Native React Native/Expo source exists, separate from the Windows WebView app.
* Expo dependency compatibility check passed.
* iOS JavaScript/Hermes export passed (605 bundled modules).
* Three JS tests passed: connection validation, credential/request handling, and
  incompatible API rejection.
* Eleven Python tests passed: authentication, two-client shared records,
  desktop server lifecycle, student registration, persistence, class transitions,
  attendance, and request protection.
* Shared database behavior was tested with temporary records only.

## Not completed / not claimed

* No signed iOS IPA has been built, uploaded, submitted, or installed.
* No physical iPhone or macOS simulator UI test has run.
* No Apple or Expo account has been connected or signing credential collected.
* The user corrected the membership status: no paid Apple Developer membership.
* No LAN server, public tunnel, firewall rule, or external hosting was enabled.
* Real Wi-Fi connectivity, certificate trust, local-network permission, Keychain
  behavior on a device, and complete native form interaction still need testing.
* Automatic teaching, reviewed scoring/categories, and integrated robot monitoring
  remain later project phases. Current app functions cover class preparation and
  saved records; packaging does not make those later phases complete.

## Release gates, in order

1. Complete the remaining classroom behavior from the master development plan.
2. Validate native screens on a physical device, using synthetic data first.
3. Complete authentication/network setup with trusted HTTPS for real records.
4. Enroll/link the user's Apple/Expo accounts and select a unique bundle ID.
5. Create a signed internal iPhone build; test restart, disconnection, and controls.
6. Prepare privacy disclosures, support details, and App Store metadata.
7. Obtain the user's final approval for App Store/TestFlight submission.

The exported Hermes bundle in `mobile/dist` is a build-validation artifact, not
an iPhone-installable application. The existing Windows EXE remains available.
