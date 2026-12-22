plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// local.properties(不入库, 只对本机有意义)里 evcharge.debugKeystore=<路径> 那一行的路径; 没写时为 null
val debugKeystorePath: String? = rootProject.file("local.properties").takeIf { it.exists() }
    ?.readLines(Charsets.UTF_8)?.firstOrNull { it.startsWith("evcharge.debugKeystore=") }
    ?.substringAfter('=')?.trim()?.ifEmpty { null }

android {
    namespace = "com.jumpwang.evcharge"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.jumpwang.evcharge"
        minSdk = 26
        targetSdk = 35
        // 版本号。不带参数时就是这里的正式值。
        // 测试"App 内更新"要用两个只差版本号的包, 所以允许构建时临时覆盖:
        //   gradle :app:assembleDebug -PevchargeVersionCode=3 -PevchargeVersionName=1.2-rc
        versionCode = (providers.gradleProperty("evchargeVersionCode").orNull ?: "11").toInt()
        versionName = providers.gradleProperty("evchargeVersionName").orNull ?: "1.3.5"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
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
    }
    androidResources {
        // 校园离线瓦片包是 sqlite 文件, 里面已经是压缩过的图片, 不必再压缩; 不压缩还能让首次复制更快
        noCompress += "mbtiles"
    }
    // 签名: Android 只允许用同一个密钥签过的包覆盖安装(App 里的更新功能靠这一点), 所以构建固定用同一份密钥文件。
    // 调试签名默认用 ~/.android/debug.keystore; 本机可以在 local.properties(不入库)里写
    // evcharge.debugKeystore=<路径> 指定另一份(比如备份在项目外的那份), 没写就用默认位置。
    // 写了路径而文件不在时构建会报错, 不会悄悄换一把密钥。取值见文件开头的 debugKeystorePath
    signingConfigs {
        getByName("debug") {
            debugKeystorePath?.let { storeFile = rootProject.file(it) }
        }
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.09.03")
    implementation(composeBom)

    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.activity:activity-compose:1.9.2")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.6")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-core")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.google.zxing:core:3.5.3")
    // App 内嵌的离线地图(开源控件). 瓦片包放在 assets 里, 不联网
    implementation("org.osmdroid:osmdroid-android:6.1.20")
}
