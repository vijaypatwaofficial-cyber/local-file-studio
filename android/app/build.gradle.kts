plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

android {
    namespace = "com.localfilestudio.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.localfilestudio.app"
        minSdk = 24
        targetSdk = 34
        versionCode = 1
        versionName = "1.0.0"

        ndk {
            abiFilters += listOf("arm64-v8a", "armeabi-v7a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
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
}

chaquopy {
    defaultConfig {
        version = "3.11"
        pip {
            install("fastapi==0.109.2")
            install("pydantic==1.10.18")
            install("uvicorn")
            install("python-multipart")
            install("pillow")
            install("pypdf")
            install("fpdf2")
            install("fonttools")
            install("python-pptx")
            install("python-docx")
            install("openpyxl")
            install("markdown")
            install("beautifulsoup4")
            install("lxml")
            install("cryptography")
            install("msoffcrypto-tool")
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.activity:activity-ktx:1.9.0")
}
