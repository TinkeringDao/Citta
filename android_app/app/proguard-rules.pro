# Preserve runtime annotations; kotlinx-serialization-r8.pro (bundled in AAR) handles @Serializable with allowobfuscation
-keepattributes *Annotation*, InnerClasses, Signature, EnclosingMethod
-dontnote kotlinx.serialization.AnnotationsKt

-keepclassmembers class kotlinx.serialization.json.** {
    *** Companion;
}
-keepclasseswithmembers class kotlinx.serialization.json.** {
    kotlinx.serialization.KSerializer serializer(...);
}
-keepclassmembers class dev.tinkeringdao.citta.** {
    *** Companion;
}
-keepclasseswithmembers class dev.tinkeringdao.citta.** {
    kotlinx.serialization.KSerializer serializer(...);
}

# Preserve Nordic MCUmgr BLE DFU CBOR/Jackson models (compiled under io.runtime.mcumgr.**) and BLE transport
-keep class io.runtime.mcumgr.** { *; }
-keep class no.nordicsemi.android.ble.** { *; }
-dontwarn org.slf4j.**
-dontwarn com.fasterxml.jackson.**

# Strip verbose & debug Android Log statements from release DEX bytecode
-assumenosideeffects class android.util.Log {
    public static int v(...);
    public static int d(...);
}
