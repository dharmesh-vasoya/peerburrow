plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

// One number for all apps.
val number = Regex("VERSION = \"(.+?)\"").find(File(rootDir.parentFile, "version.py").readText())!!.groupValues[1]

android {
    namespace = "com.udppunch.app"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.udppunch.app"
        minSdk = 29
        targetSdk = 35
        versionCode = number.split(".").let { it[0].toInt() * 100 + it[1].toInt() }
        versionName = number
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            // For your own phones. Use a key of your own before giving the app to others.
            signingConfig = signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true }
}

// The same tested engine as on Windows and Linux, copied in at build time.
val engine = tasks.register<Sync>("engine") {
    from(rootDir.parentFile) {
        include("secure.py", "link.py", "files.py", "keys.py", "mqtt.py", "meet.py", "streams.py", "previews.py", "version.py", "media.py", "vault.py", "session.py")
    }
    into(layout.buildDirectory.dir("engine"))
}

chaquopy {
    defaultConfig {
        version = "3.12"
        pip { install("cryptography==42.0.8") }
    }
    sourceSets.getByName("main") { srcDir(layout.buildDirectory.dir("engine").get().asFile) }
}

tasks.configureEach {
    if (name.startsWith("merge") && name.endsWith("PythonSources")) dependsOn(engine)
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.media3:media3-exoplayer:1.5.1")
    implementation("androidx.media3:media3-ui:1.5.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
}
