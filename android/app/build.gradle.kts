import java.net.URI
import java.security.MessageDigest

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// openWakeWord modeliai (Apache 2.0 / hey_jarvis: CC BY-NC-SA 4.0, asmeniniam naudojimui).
// Neįkeliami į repo: atsisiunčiami surinkimo metu ir patikrinami pagal SHA-256.
val wakeWordModels = mapOf(
    "melspectrogram.onnx" to "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
    "embedding_model.onnx" to "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
    "hey_jarvis_v0.1.onnx" to "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
)
val modelsDir = layout.buildDirectory.dir("generated/wakeword-assets")

val downloadWakeWordModels by tasks.registering {
    description = "Atsisiunčia openWakeWord modelius į assets"
    val outDir = modelsDir
    outputs.dir(outDir)
    doLast {
        val dir = outDir.get().asFile.also { it.mkdirs() }
        for ((name, sha) in wakeWordModels) {
            val file = File(dir, name)
            if (file.exists() && sha256(file) == sha) continue
            val url = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/$name"
            logger.lifecycle("Siunčiamas $url")
            URI(url).toURL().openStream().use { input -> file.outputStream().use { input.copyTo(it) } }
            val actual = sha256(file)
            check(actual == sha) { "$name SHA-256 nesutampa: $actual" }
        }
    }
}

// Pagrindinis ekranas – tas pats HUD kaip kompiuteryje (jarvis/static/hud.html), kad atrodytų vienodai
val hudDir = layout.buildDirectory.dir("generated/hud-assets")
val copyHud by tasks.registering(Copy::class) {
    description = "Nukopijuoja kompiuterio HUD puslapį į programėlę"
    from(rootProject.file("../jarvis/static/hud.html"))
    into(hudDir)
}

fun sha256(file: File): String =
    MessageDigest.getInstance("SHA-256").digest(file.readBytes()).joinToString("") { "%02x".format(it) }

android {
    namespace = "lt.jarvis.android"
    compileSdk = 35

    defaultConfig {
        applicationId = "lt.jarvis.android"
        minSdk = 29
        targetSdk = 35
        versionCode = (System.getenv("GITHUB_RUN_NUMBER") ?: "1").toInt()
        versionName = "0.1.${System.getenv("GITHUB_RUN_NUMBER") ?: "0"}"
        // Samsung S25 ir kiti nauji telefonai: tik 64 bitų ARM (APK ~3 kartus mažesnis)
        ndk { abiFilters += "arm64-v8a" }
    }

    // Tas pats raktas kiekvienam surinkimui, kad naują APK būtų galima įdiegti ant seno
    // (kitaip Android reikalauja ištrinti programėlę). Raktas nėra paslaptis: jis tik
    // užtikrina, kad atnaujinimai būtų vienodai pasirašyti.
    signingConfigs {
        create("jarvis") {
            storeFile = file("jarvis-signing.jks")
            storePassword = "jarvis-android"
            keyAlias = "jarvis"
            keyPassword = "jarvis-android"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("jarvis")
        }
        debug {
            signingConfig = signingConfigs.getByName("jarvis")
        }
    }

    sourceSets["main"].assets.srcDir(modelsDir)
    sourceSets["main"].assets.srcDir(hudDir)

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        buildConfig = true
    }
    androidResources {
        noCompress += "onnx"
    }
    packaging {
        resources {
            // Anthropic SDK priklausomybės (Jackson, OkHttp, Kotlin) turi vienodų META-INF failų
            excludes += setOf(
                "META-INF/DEPENDENCIES",
                "META-INF/LICENSE*",
                "META-INF/NOTICE*",
                "META-INF/*.kotlin_module",
                "**/module-info.class",
                "META-INF/INDEX.LIST",
            )
            pickFirsts += "META-INF/FastDoubleParser-*"
        }
    }
}

tasks.named("preBuild") { dependsOn(downloadWakeWordModels, copyHud) }

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.20.0")
    // Claude tiesiai iš telefono, kai kompiuteris išjungtas
    implementation("com.anthropic:anthropic-java:3.21.0")
    // LG televizoriaus webOS WebSocket ryšys (be kompiuterio)
    implementation("com.squareup.okhttp3:okhttp:4.12.0")

    // Android Auto: Jarvis mašinos ekrane, prisijungimas prie mašinos ir jos duomenys (modelis, kuras, rida)
    implementation("androidx.car.app:app:1.4.0")
    implementation("androidx.car.app:app-projected:1.4.0")

    testImplementation("junit:junit:4.13.2")
}
