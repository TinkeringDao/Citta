-keepattributes *Annotation*
-keepclassmembers class dev.tinkeringdao.citta.data.** { *; }

-assumenosideeffects class android.util.Log {
    public static int v(...);
    public static int d(...);
}
