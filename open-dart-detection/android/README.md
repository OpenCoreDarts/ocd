# OCD Board

OCD Board is the Android app for a wall tablet at the dartboard. It finds the board on the local network, keeps the screen on, and shows the board page full screen.

## What a build needs

- JDK 17. The Gradle files compile Java and Kotlin to 17 (`sourceCompatibility`, `targetCompatibility`, `jvmTarget`).
- Android SDK Platform 35. The app module sets `compileSdk = 35` and `targetSdk = 35`. `minSdk` is 26.
- Android SDK Build-Tools. The Gradle files do not set `buildToolsVersion`; Android Gradle Plugin 8.7.3 chooses the package.
- `ANDROID_HOME` pointing at the SDK root.

The wrapper uses Gradle 8.9.

## Debug build

From this directory:

```bash
./gradlew assembleDebug
```

The debug APK is `app/build/outputs/apk/debug/app-debug.apk`. A debug build needs no keystore. It installs beside a release build: the application id gets a `.dev` suffix.

## Unit tests and ktlint

```bash
./gradlew testDebugUnitTest
./gradlew ktlintCheck
```

## Source build and release build

A source build uses application id `org.opendart.board` and a blank update address, so the in-app updater stays off.

A release build needs these environment variables, which `app/build.gradle.kts` reads:

- `OCD_BOARD_KEYSTORE_FILE`
- `OCD_BOARD_KEYSTORE_PASSWORD`
- `OCD_BOARD_KEY_ALIAS`
- `OCD_BOARD_KEY_PASSWORD`

A debug build needs none of them.
