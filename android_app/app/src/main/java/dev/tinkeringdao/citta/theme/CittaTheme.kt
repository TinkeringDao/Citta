package dev.tinkeringdao.citta.theme

import android.app.Activity
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat

enum class CittaThemeId(val storageKey: String) {
    OLED_MATTE("oled-matte"),
    PALE_BLUE("pale-blue"),
    PALE_GREEN("pale-green"),
    GRUVBOX("gruvbox"),
    PAPER_LIGHT("paper-light");

    companion object {
        fun fromKey(key: String?): CittaThemeId =
            entries.firstOrNull { it.storageKey == key } ?: OLED_MATTE
    }
}

@Immutable
data class CittaPalette(
    val id: CittaThemeId,
    val displayName: String,
    val subtitle: String,
    val isDark: Boolean,
    val canvas: Color,
    val surface: Color,
    val surfaceSubtle: Color,
    val border: Color,
    val borderStrong: Color,
    val inkPrimary: Color,
    val inkSecondary: Color,
    val inkMuted: Color,
    /** Primary interactive button fill & 1dp border (quiet matte surface, never blinding white). */
    val actionBg: Color,
    val actionBorder: Color,
    val actionInk: Color,
    /** Restrained single focal accent (logo core dot, active indicator hairline, focus state). */
    val accent: Color,
    /** Quiet secondary telemetry dot (desaturated, never glowing cyan/neon). */
    val beacon: Color,
    val success: Color,
    val warning: Color,
    val danger: Color,
)

object CittaPalettes {
    val OledMatte = CittaPalette(
        id = CittaThemeId.OLED_MATTE,
        displayName = "OLED Matte",
        subtitle = "True black, quiet graphite rules",
        isDark = true,
        canvas = Color(0xFF000000),
        surface = Color(0xFF0A0A0C),
        surfaceSubtle = Color(0xFF121316),
        border = Color(0xFF1F2025),
        borderStrong = Color(0xFF34363E),
        inkPrimary = Color(0xFFEDECE7),
        inkSecondary = Color(0xFF9C9B95),
        inkMuted = Color(0xFF63635F),
        actionBg = Color(0xFF17181C),
        actionBorder = Color(0xFF424652),
        actionInk = Color(0xFFEDECE7),
        accent = Color(0xFFC92A2A),
        beacon = Color(0xFF6B8F8A),
        success = Color(0xFF5FA372),
        warning = Color(0xFFC49245),
        danger = Color(0xFFC94A4A),
    )

    val PaleBlue = CittaPalette(
        id = CittaThemeId.PALE_BLUE,
        displayName = "Pale Blue",
        subtitle = "Muted Nordic slate, hairline ice rules",
        isDark = true,
        canvas = Color(0xFF0F141A),
        surface = Color(0xFF141B23),
        surfaceSubtle = Color(0xFF1B242F),
        border = Color(0xFF253240),
        borderStrong = Color(0xFF476078),
        inkPrimary = Color(0xFFE6EDF4),
        inkSecondary = Color(0xFF9AB0C4),
        inkMuted = Color(0xFF647A8F),
        actionBg = Color(0xFF1D2835),
        actionBorder = Color(0xFF6889A3),
        actionInk = Color(0xFFE6EDF4),
        accent = Color(0xFF7EA2BA),
        beacon = Color(0xFF627E99),
        success = Color(0xFF7CA382),
        warning = Color(0xFFC8AD73),
        danger = Color(0xFFB8636A),
    )

    val PaleGreen = CittaPalette(
        id = CittaThemeId.PALE_GREEN,
        displayName = "Pale Green",
        subtitle = "Deep cedar charcoal, calm sage rules",
        isDark = true,
        canvas = Color(0xFF111613),
        surface = Color(0xFF171E1A),
        surfaceSubtle = Color(0xFF1E2722),
        border = Color(0xFF27332C),
        borderStrong = Color(0xFF4A6151),
        inkPrimary = Color(0xFFE9F0EA),
        inkSecondary = Color(0xFFA0B3A3),
        inkMuted = Color(0xFF6A7D6D),
        actionBg = Color(0xFF1F2B23),
        actionBorder = Color(0xFF748F6B),
        actionInk = Color(0xFFE9F0EA),
        accent = Color(0xFF8CA67B),
        beacon = Color(0xFF6D907B),
        success = Color(0xFF8CA67B),
        warning = Color(0xFFC5A86E),
        danger = Color(0xFFC46D6E),
    )

    val Gruvbox = CittaPalette(
        id = CittaThemeId.GRUVBOX,
        displayName = "Gruvbox",
        subtitle = "Warm charcoal, parchment ink",
        isDark = true,
        canvas = Color(0xFF1D2021),
        surface = Color(0xFF252423),
        surfaceSubtle = Color(0xFF2E2C2B),
        border = Color(0xFF3C3836),
        borderStrong = Color(0xFF665C54),
        inkPrimary = Color(0xFFEBDBB2),
        inkSecondary = Color(0xFFB5A78D),
        inkMuted = Color(0xFF85796B),
        actionBg = Color(0xFF353230),
        actionBorder = Color(0xFF8E7F6B),
        actionInk = Color(0xFFEBDBB2),
        accent = Color(0xFFCC4B37),
        beacon = Color(0xFFC49B3E),
        success = Color(0xFF98971A),
        warning = Color(0xFFD68928),
        danger = Color(0xFFCC4B37),
    )

    val PaperLight = CittaPalette(
        id = CittaThemeId.PAPER_LIGHT,
        displayName = "Paper Light",
        subtitle = "Warm mineral paper, hairline rules",
        isDark = false,
        canvas = Color(0xFFF5F4EF),
        surface = Color(0xFFFCFBF8),
        surfaceSubtle = Color(0xFFECEAE2),
        border = Color(0xFFE0DDD3),
        borderStrong = Color(0xFFB8B4A7),
        inkPrimary = Color(0xFF17191C),
        inkSecondary = Color(0xFF565B63),
        inkMuted = Color(0xFF878C94),
        actionBg = Color(0xFFE8E5DC),
        actionBorder = Color(0xFF9B9689),
        actionInk = Color(0xFF17191C),
        accent = Color(0xFFC92A2A),
        beacon = Color(0xFF2A6F6D),
        success = Color(0xFF2B6E44),
        warning = Color(0xFF9C631E),
        danger = Color(0xFFB53232),
    )

    val all: List<CittaPalette> = listOf(OledMatte, PaleBlue, PaleGreen, Gruvbox, PaperLight)

    fun forId(id: CittaThemeId): CittaPalette = when (id) {
        CittaThemeId.OLED_MATTE -> OledMatte
        CittaThemeId.PALE_BLUE -> PaleBlue
        CittaThemeId.PALE_GREEN -> PaleGreen
        CittaThemeId.GRUVBOX -> Gruvbox
        CittaThemeId.PAPER_LIGHT -> PaperLight
    }
}

val LocalCittaPalette = staticCompositionLocalOf { CittaPalettes.OledMatte }

@Composable
fun CittaTheme(
    themeId: CittaThemeId = CittaThemeId.OLED_MATTE,
    content: @Composable () -> Unit,
) {
    val target = CittaPalettes.forId(themeId)
    val animSpec = tween<Color>(durationMillis = 180)
    val canvas by animateColorAsState(target.canvas, animSpec, label = "canvas")
    val surface by animateColorAsState(target.surface, animSpec, label = "surface")
    val surfaceSubtle by animateColorAsState(target.surfaceSubtle, animSpec, label = "surfaceSubtle")
    val border by animateColorAsState(target.border, animSpec, label = "border")
    val borderStrong by animateColorAsState(target.borderStrong, animSpec, label = "borderStrong")
    val inkPrimary by animateColorAsState(target.inkPrimary, animSpec, label = "inkPrimary")
    val inkSecondary by animateColorAsState(target.inkSecondary, animSpec, label = "inkSecondary")
    val inkMuted by animateColorAsState(target.inkMuted, animSpec, label = "inkMuted")
    val actionBg by animateColorAsState(target.actionBg, animSpec, label = "actionBg")
    val actionBorder by animateColorAsState(target.actionBorder, animSpec, label = "actionBorder")
    val actionInk by animateColorAsState(target.actionInk, animSpec, label = "actionInk")
    val accent by animateColorAsState(target.accent, animSpec, label = "accent")
    val beacon by animateColorAsState(target.beacon, animSpec, label = "beacon")

    val palette = target.copy(
        canvas = canvas,
        surface = surface,
        surfaceSubtle = surfaceSubtle,
        border = border,
        borderStrong = borderStrong,
        inkPrimary = inkPrimary,
        inkSecondary = inkSecondary,
        inkMuted = inkMuted,
        actionBg = actionBg,
        actionBorder = actionBorder,
        actionInk = actionInk,
        accent = accent,
        beacon = beacon,
    )

    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val window = (view.context as? Activity)?.window ?: return@SideEffect
            WindowCompat.getInsetsController(window, view).apply {
                isAppearanceLightStatusBars = !target.isDark
                isAppearanceLightNavigationBars = !target.isDark
            }
        }
    }

    val colorScheme = if (target.isDark) {
        darkColorScheme(
            primary = palette.actionBg,
            secondary = palette.accent,
            background = palette.canvas,
            surface = palette.surface,
            surfaceVariant = palette.surfaceSubtle,
            onPrimary = palette.actionInk,
            onBackground = palette.inkPrimary,
            onSurface = palette.inkPrimary,
            onSurfaceVariant = palette.inkSecondary,
            outline = palette.border,
            error = palette.danger,
        )
    } else {
        lightColorScheme(
            primary = palette.actionBg,
            secondary = palette.accent,
            background = palette.canvas,
            surface = palette.surface,
            surfaceVariant = palette.surfaceSubtle,
            onPrimary = palette.actionInk,
            onBackground = palette.inkPrimary,
            onSurface = palette.inkPrimary,
            onSurfaceVariant = palette.inkSecondary,
            outline = palette.border,
            error = palette.danger,
        )
    }

    CompositionLocalProvider(LocalCittaPalette provides palette) {
        MaterialTheme(colorScheme = colorScheme, content = content)
    }
}
