plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

android {
    namespace = "dev.tinkeringdao.citta"
    compileSdk = 35

    defaultConfig {
        applicationId = "dev.tinkeringdao.citta"
        minSdk = 31
        targetSdk = 35
        versionCode = 8
        versionName = "1.4.1"
    }

    flavorDimensions += "mode"
    productFlavors {
        create("companion") {
            dimension = "mode"
            buildConfigField("boolean", "STANDALONE_SUPPORTED", "false")
            ndk {
                abiFilters += listOf("arm64-v8a", "armeabi-v7a", "x86_64")
            }
        }
        create("standalone") {
            dimension = "mode"
            buildConfigField("boolean", "STANDALONE_SUPPORTED", "true")
            ndk {
                abiFilters += listOf("arm64-v8a")
            }
        }
    }

    signingConfigs {
        val ksPath = System.getenv("CITTA_KEYSTORE_PATH").orEmpty()
        val ksPass = System.getenv("CITTA_KEYSTORE_PASSWORD").orEmpty()
        val keyAliasEnv = System.getenv("CITTA_KEY_ALIAS").orEmpty()
        val keyPass = System.getenv("CITTA_KEY_PASSWORD").orEmpty()
        if (ksPath.isNotBlank() && ksPass.isNotBlank() && keyAliasEnv.isNotBlank() && keyPass.isNotBlank()) {
            create("release") {
                storeFile = file(ksPath)
                storePassword = ksPass
                keyAlias = keyAliasEnv
                keyPassword = keyPass
            }
        }
    }

    buildTypes {
        release {
            signingConfigs.findByName("release")?.let { signingConfig = it }
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

dependencies {
    val composeBom = platform(libs.androidx.compose.bom)
    implementation(composeBom)

    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.activity.compose)

    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.material.icons)
    debugImplementation(libs.androidx.compose.ui.tooling)

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.okhttp)
    implementation("no.nordicsemi.android:mcumgr-ble:2.5.0")

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
}
