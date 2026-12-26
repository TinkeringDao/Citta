plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

android {
    namespace = "dev.tinkeringdao.citta"
    compileSdk = 35
    ndkVersion = "29.0.13113456"

    defaultConfig {
        applicationId = "dev.tinkeringdao.citta"
        minSdk = 31
        targetSdk = 35
        versionCode = 10
        versionName = "1.5.1"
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
        jniLibs {
            useLegacyPackaging = true
            excludes += setOf("**/libsherpa-onnx-c-api.so", "**/libsherpa-onnx-cxx-api.so")
        }
    }

    testOptions {
        unitTests.isIncludeAndroidResources = true
        unitTests.all {
            val depsDir = layout.buildDirectory.dir("robolectric-deps").get().asFile
            it.systemProperty("robolectric.offline", "true")
            it.systemProperty("robolectric.dependency.dir", depsDir.absolutePath)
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

    add("standaloneImplementation", project(":lib-sherpa-onnx"))
    add("standaloneImplementation", project(":lib-llama-android"))

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation("org.robolectric:robolectric:4.14.1")
    testImplementation("androidx.test:core:1.6.1")
}

val robolectricSdk by configurations.creating {
    isTransitive = false
}

dependencies {
    robolectricSdk("org.robolectric:android-all-instrumented:15-robolectric-12650502-i7")
}

val syncRobolectricSdk = tasks.register<Sync>("syncRobolectricSdk") {
    from(robolectricSdk)
    into(layout.buildDirectory.dir("robolectric-deps"))
}

tasks.withType<Test>().configureEach {
    dependsOn(syncRobolectricSdk)
}
