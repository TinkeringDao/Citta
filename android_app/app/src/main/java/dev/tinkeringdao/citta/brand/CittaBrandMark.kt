package dev.tinkeringdao.citta.brand

import android.provider.Settings
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Palette
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.tinkeringdao.citta.theme.LocalCittaPalette

/** Exact Concept A ("Sculpted Aperture") master vector contour on a 256x256 grid. */
private const val APERTURE_SVG_PATH =
    "M 182.09 177.61 Q 168.84 186.14 162.32 188.71 Q 155.79 191.28 149.04 192.43 " +
        "Q 142.28 193.58 135.54 193.3 Q 128.8 193.03 122.28 191.37 Q 115.76 189.71 109.65 186.74 " +
        "Q 103.54 183.77 98.05 179.61 Q 92.55 175.44 87.91 170.27 Q 83.28 165.1 79.77 159.22 " +
        "Q 76.27 153.33 74.1 147.06 Q 71.93 140.8 71.21 134.4 Q 70.48 128 71.21 121.6 " +
        "Q 71.93 115.2 74.1 108.94 Q 76.27 102.67 79.77 96.78 Q 83.28 90.9 87.91 85.73 " +
        "Q 92.55 80.56 98.05 76.39 Q 103.54 72.23 109.65 69.26 Q 115.76 66.29 122.28 64.63 " +
        "Q 128.8 62.97 135.54 62.7 Q 142.28 62.42 149.04 63.57 Q 155.79 64.72 162.32 67.29 " +
        "Q 168.84 69.86 175.47 74.13 L 182.09 78.39 A 12 12 0 0 0 197.06 59.64 " +
        "Q 183.53 46.78 174.76 41.8 Q 166 36.81 156.25 33.89 Q 146.5 30.96 136.24 30.27 " +
        "Q 125.98 29.58 115.71 31.19 Q 105.45 32.8 95.66 36.63 Q 85.88 40.46 77.01 46.32 " +
        "Q 68.15 52.18 60.6 59.81 Q 53.04 67.44 47.17 76.56 Q 41.3 85.68 37.52 95.93 " +
        "Q 33.75 106.19 32.43 117.1 Q 31.12 128 32.43 138.9 Q 33.75 149.81 37.52 160.07 " +
        "Q 41.3 170.32 47.17 179.44 Q 53.04 188.56 60.6 196.19 Q 68.15 203.82 77.01 209.68 " +
        "Q 85.88 215.54 95.66 219.37 Q 105.45 223.2 115.71 224.81 Q 125.98 226.42 136.24 225.73 " +
        "Q 146.5 225.04 156.25 222.11 Q 166 219.19 174.76 214.2 Q 183.53 209.22 190.3 202.79 " +
        "L 197.06 196.36 A 12 12 0 0 0 182.09 177.61 Z"

@Composable
fun CittaBrandMark(
    size: Dp = 36.dp,
    animate: Boolean = true,
    inkColor: Color = LocalCittaPalette.current.inkPrimary,
    coreColor: Color = LocalCittaPalette.current.accent,
    beaconColor: Color = LocalCittaPalette.current.beacon,
    modifier: Modifier = Modifier,
) {
    val context = LocalContext.current
    val reducedMotion = remember(context) {
        try {
            Settings.Global.getFloat(
                context.contentResolver,
                Settings.Global.ANIMATOR_DURATION_SCALE,
                1f,
            ) == 0f
        } catch (_: Exception) {
            false
        }
    }
    val aperturePath = remember { PathParser().parsePathString(APERTURE_SVG_PATH).toPath() }

    val corePulse: Float
    val beaconAlpha: Float
    if (animate && !reducedMotion) {
        val transition = rememberInfiniteTransition(label = "citta-mark-loop")
        val p by transition.animateFloat(
            initialValue = 0f,
            targetValue = 1f,
            animationSpec = infiniteRepeatable(
                animation = tween(durationMillis = 3600, easing = FastOutSlowInEasing),
                repeatMode = RepeatMode.Reverse,
            ),
            label = "core-breath",
        )
        corePulse = p
        beaconAlpha = 1f - (p * 0.42f)
    } else {
        corePulse = 0.5f
        beaconAlpha = 0.92f
    }

    Canvas(modifier = modifier.size(size)) {
        val sx = this.size.width / 256f
        val sy = this.size.height / 256f
        withTransform({ scale(sx, sy, pivot = Offset.Zero) }) {
            // Sculpted lowercase 'c' aperture
            drawPath(path = aperturePath, color = inkColor)

            // Calm ambient halo breathing behind Thought Core
            val haloRadius = 24f + (10f * corePulse)
            drawCircle(
                color = coreColor.copy(alpha = 0.10f + 0.20f * corePulse),
                radius = haloRadius,
                center = Offset(144f, 128f),
            )
            // Signature Thought Core dot
            drawCircle(
                color = coreColor,
                radius = 22.5f + (2.2f * corePulse),
                center = Offset(144f, 128f),
            )
            // Outer Recall Beacon dot (counter-phased quiet glow)
            drawCircle(
                color = beaconColor.copy(alpha = beaconAlpha),
                radius = 12f,
                center = Offset(218f, 188f),
            )
        }
    }
}

@Composable
fun CittaTopBar(
    statusLabel: String,
    isConnected: Boolean,
    isCharging: Boolean,
    batteryPercent: Int?,
    onRefreshClick: () -> Unit,
    onCycleThemeClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val palette = LocalCittaPalette.current
    Row(
        modifier = modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        // Left: Sculpted Aperture mark + lowercase 'citta' + tagline
        Row(verticalAlignment = Alignment.CenterVertically) {
            CittaBrandMark(size = 38.dp, animate = true)
            Spacer(modifier = Modifier.width(10.dp))
            Column {
                Text(
                    text = "citta",
                    color = palette.inkPrimary,
                    fontSize = 23.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = (-0.5).sp,
                )
                Text(
                    text = "never forget your mind",
                    color = palette.inkMuted,
                    fontSize = 11.sp,
                    letterSpacing = 0.2.sp,
                )
            }
        }

        // Right: quick theme cycler + compact 1dp-bordered connection/battery pill
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = palette.surface,
                border = BorderStroke(1.dp, palette.border),
                modifier = Modifier.clickable(onClick = onCycleThemeClick),
            ) {
                Icon(
                    imageVector = Icons.Outlined.Palette,
                    contentDescription = "Switch theme",
                    tint = palette.inkSecondary,
                    modifier = Modifier.padding(7.dp).size(16.dp),
                )
            }

            val dotColor = if (isConnected) palette.success else palette.warning
            val batteryPart = when {
                batteryPercent == null -> ""
                isCharging -> " · ⚡$batteryPercent%"
                else -> " · $batteryPercent%"
            }
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = palette.surface,
                border = BorderStroke(1.dp, if (isConnected) palette.borderStrong else palette.border),
                modifier = Modifier.clickable(onClick = onRefreshClick),
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Canvas(modifier = Modifier.size(7.dp)) {
                        drawCircle(color = dotColor)
                    }
                    Text(
                        text = "$statusLabel$batteryPart",
                        color = palette.inkPrimary,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Medium,
                    )
                }
            }
        }
    }
}
