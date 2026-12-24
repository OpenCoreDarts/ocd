import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("org.jlleitschuh.gradle.ktlint")
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val releaseKeystore: File? = System.getenv("OCD_BOARD_KEYSTORE_FILE")?.let { file(it) }?.takeIf { it.exists() }
// Source / DIY builds default to the open namespace (org.opendart.board) so they never collide with
// official signed releases (com.ocdarts.board, passed via -PocdBoardApplicationId by CI).
val boardAppId: String = providers.gradleProperty("ocdBoardApplicationId")
    .orElse("org.opendart.board")
    .get()
    .trim()
    .ifEmpty { "org.opendart.board" }
// Official CI builds pass -PocdBoardUpdateBaseUrl=https://ocdarts.com. Source / DIY builds leave it
// blank so the in-app updater stays dormant and never phones home to another signer's host.
val boardUpdateBaseUrl: String = providers.gradleProperty("ocdBoardUpdateBaseUrl")
    .orElse("")
    .get()
    .trim()
    .trimEnd('/')

android {
    namespace = "org.opendart.board"
    compileSdk = 35

    defaultConfig {
        applicationId = boardAppId
        minSdk = 26
        targetSdk = 35
        versionCode = 26
        versionName = "0.1.25"
        buildConfigField("String", "UPDATE_BASE_URL", "\"$boardUpdateBaseUrl\"")
    }

    signingConfigs {
        create("release") {
            if (releaseKeystore != null) {
                storeFile = releaseKeystore
                storePassword = System.getenv("OCD_BOARD_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("OCD_BOARD_KEY_ALIAS")
                keyPassword = System.getenv("OCD_BOARD_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            // Release shrinking stays on. Play Protect rejects an unshrunk sideload.
            // Do not turn it off to debug a release.
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            if (releaseKeystore != null) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
        // A debug build installs BESIDE the release one ("OCD Board dev", src/debug/res): a debug
        // APK can never replace the release-signed app on the board tablet, and uninstalling that
        // loses the remembered board.
        debug {
            applicationIdSuffix = ".dev"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        buildConfig = true
    }

    testOptions {
        unitTests.isIncludeAndroidResources = true
        unitTests.isReturnDefaultValues = true
        unitTests.all {
            it.systemProperty("ocdBoardApplicationId", boardAppId)
            it.systemProperty("ocdBoardUpdateBaseUrl", boardUpdateBaseUrl)
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

dependencies {
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.webkit:webkit:1.12.1")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("com.google.android.material:material:1.12.0")
    // The live QR scanner: CameraX for the frames, ZXing core to read
    // them. Offline, no Play services.
    val cameraX = "1.4.1"
    implementation("androidx.camera:camera-camera2:$cameraX")
    implementation("androidx.camera:camera-lifecycle:$cameraX")
    implementation("androidx.camera:camera-view:$cameraX")
    implementation("com.google.zxing:core:3.5.3")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.14.1")
    testImplementation("androidx.test:core:1.6.1")
    testImplementation("org.json:json:20240303")
    testImplementation("org.mozilla:rhino:1.7.15")
}

afterEvaluate {
    tasks.named("assembleRelease").configure {
        doFirst {
            if (releaseKeystore == null) {
                throw GradleException("OCD Board release needs OCD_BOARD_KEYSTORE_*")
            }
        }
    }
}

// Kotlin lint/format; rules come from the repo's .editorconfig.
ktlint {
    version.set("1.5.0")
}
