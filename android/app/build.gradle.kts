plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "ai.opensarix.companion"
    compileSdk = 35

    defaultConfig {
        applicationId = "ai.opensarix.companion"
        // 26 = adaptive icon + AndroidKeyStore AES-GCM dono bina backport ke.
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
    }

    buildTypes {
        release {
            // Signing config abhi nahi hai — release APK/AAB banane se pehle
            // apna keystore lagao (README). Minify signing ke saath test
            // karke hi on karna, isiliye abhi band hai.
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    // Jaan-bujh kar koi external dependency nahi: UI Android framework se,
    // HTTP HttpURLConnection se, JSON org.json (Android me built-in) se,
    // token AndroidKeyStore se. Kotlin stdlib plugin khud jodta hai.
    // Isse supply-chain aur version-jhanjhat dono kam rehte hain.
}
