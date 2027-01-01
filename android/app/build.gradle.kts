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
            install("fastapi>=0.115.0")
            install("uvicorn>=0.30.0")
            install("python-multipart>=0.0.12")
            install("pillow>=11.0.0")
            install("pypdf>=5.0.0")
            install("fpdf2>=2.8.0")
            install("fonttools>=4.54.0")
            install("python-pptx>=1.0.0")
            install("python-docx>=1.1.0")
            install("openpyxl>=3.1.5")
            install("markdown>=3.7")
            install("beautifulsoup4>=4.12.3")
            install("lxml>=5.3.0")
            install("cryptography>=44.0.0")
            install("msoffcrypto-tool>=5.4.0")
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.activity:activity-ktx:1.9.0")
}
