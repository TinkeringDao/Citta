package dev.tinkeringdao.citta.theme

import android.app.Activity
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.SideEffect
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
    val surfaceRaised: Color,
    val border: Color,
    val borderStrong: Color,
    val inkPrimary: Color,
    val inkSecondary: Color,
    val inkMuted: Color,
    val accent: Color,
    val beacon: Color,
    val success: Color,
    val warning: Color,
    val danger: Color,
)

object CittaPalettes {
    val OledMatte = CittaPalette(
        id = CittaThemeId.OLED_MATTE,
        displayName = "OLED Matte",
        subtitle = "True black · hairline graphite · crimson",
        isDark = true,
        canvas = Color(0xFF000000),
        surface = Color(0xFF090A0C),
        surfaceRaised = Color(0xFF111317),
        border = Color(0xFF23262E),
        borderStrong = Color(0xFF3A3F4B),
        inkPrimary = Color(0xFFF3F2EC),
        inkSecondary = Color(0xFFA8ADB8),
        inkMuted = Color(0xFF6B717D),
        accent = Color(0xFFD71921),
        beacon = Color(0xFF5BC0B4),
        success = Color(0xFF4ADE80),
        warning = Color(0xFFF59E0B),
        danger = Color(0xFFEF4444),
    )

    val PaleBlue = CittaPalette(
        id = CittaThemeId.PALE_BLUE,
        displayName = "Pale Blue",
        subtitle = "Omarchy Frost · slate · pale ice borders",
        isDark = true,
        canvas = Color(0xFF0D131C),
        surface = Color(0xFF121A26),
        surfaceRaised = Color(0xFF192434),
        border = Color(0xFF5C87A6),
        borderStrong = Color(0xFF88C0D0),
        inkPrimary = Color(0xFFE8F1F8),
        inkSecondary = Color(0xFFA9C1D4),
        inkMuted = Color(0xFF6E89A1),
        accent = Color(0xFF88C0D0),
        beacon = Color(0xFF81A1C1),
        success = Color(0xFFA3BE8C),
        warning = Color(0xFFEBCB8B),
        danger = Color(0xFFBF616A),
    )

    val PaleGreen = CittaPalette(
        id = CittaThemeId.PALE_GREEN,
        displayName = "Pale Green",
        subtitle = "Omarchy Sage · forest moss · pale sage borders",
        isDark = true,
        canvas = Color(0xFF131A16),
        surface = Color(0xFF1A231E),
        surfaceRaised = Color(0xFF222E27),
        border = Color(0xFF5F7D63),
        borderStrong = Color(0xFFA7C080),
        inkPrimary = Color(0xFFEBF3EC),
        inkSecondary = Color(0xFFB3C7B6),
        inkMuted = Color(0xFF768C7A),
        accent = Color(0xFFA7C080),
        beacon = Color(0xFF83C092),
        success = Color(0xFFA7C080),
        warning = Color(0xFFDBBC7F),
        danger = Color(0xFFE67E80),
    )

    val Gruvbox = CittaPalette(
        id = CittaThemeId.GRUVBOX,
        displayName = "Gruvbox",
        subtitle = "Warm charcoal · cream ink · ember",
        isDark = true,
        canvas = Color(0xFF1D2021),
        surface = Color(0xFF282828),
        surfaceRaised = Color(0xFF32302F),
        border = Color(0xFF504945),
        borderStrong = Color(0xFF7C6F64),
        inkPrimary = Color(0xFFEBDBB2),
        inkSecondary = Color(0xFFBDAE93),
        inkMuted = Color(0xFF928374),
        accent = Color(0xFFFB4934),
        beacon = Color(0xFFFABD2F),
        success = Color(0xFFB8BB26),
        warning = Color(0xFFFE8019),
        danger = Color(0xFFFB4934),
    )

    val PaperLight = CittaPalette(
        id = CittaThemeId.PAPER_LIGHT,
        displayName = "Paper Light",
        subtitle = "Warm mineral paper · crisp 1dp graphite",
        isDark = false,
        canvas = Color(0xFFF5F4EF),
        surface = Color(0xFFFFFFFF),
        surfaceRaised = Color(0xFFECEAE2),
        border = Color(0xFFCFCBC0),
        borderStrong = Color(0xFF9E998D),
        inkPrimary = Color(0xFF14181C),
        inkSecondary = Color(0xFF4B525B),
        inkMuted = Color(0xFF7A818B),
        accent = Color(0xFFD71921),
        beacon = Color(0xFF0E7C7B),
        success = Color(0xFF15803D),
        warning = Color(0xFFB45309),
        danger = Color(0xFFB91C1C),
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
    val palette = CittaPalettes.forId(themeId)
    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val window = (view.context as? Activity)?.window ?: return@SideEffect
            WindowCompat.getInsetsController(window, view).apply {
                isAppearanceLightStatusBars = !palette.isDark
                isAppearanceLightNavigationBars = !palette.isDark
            }
        }
    }

    val colorScheme = if (palette.isDark) {
        darkColorScheme(
            primary = palette.accent,
            secondary = palette.beacon,
            background = palette.canvas,
            surface = palette.surface,
            surfaceVariant = palette.surfaceRaised,
            onPrimary = if (palette.id == CittaThemeId.PALE_BLUE || palette.id == CittaThemeId.PALE_GREEN) palette.canvas else Color.White,
            onBackground = palette.inkPrimary,
            onSurface = palette.inkPrimary,
            onSurfaceVariant = palette.inkSecondary,
            outline = palette.border,
            error = palette.danger,
        )
    } else {
        lightColorScheme(
            primary = palette.accent,
            secondary = palette.beacon,
            background = palette.canvas,
            surface = palette.surface,
            surfaceVariant = palette.surfaceRaised,
            onPrimary = Color.White,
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
