package dev.tinkeringdao.citta.ui

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.tinkeringdao.citta.theme.LocalCittaPalette

private val ControlShape = RoundedCornerShape(6.dp)
private val PanelShape = RoundedCornerShape(8.dp)

/**
 * Quiet section block: heading sits directly on canvas with generous top breathing room,
 * followed by one flat 1dp-bordered panel (zero nested cards inside cards).
 */
@Composable
fun CittaSection(
    title: String,
    trailing: (@Composable () -> Unit)? = null,
    modifier: Modifier = Modifier,
    content: @Composable ColumnScope.() -> Unit,
) {
    val palette = LocalCittaPalette.current
    Column(modifier = modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = title,
                color = palette.inkSecondary,
                fontSize = 13.sp,
                fontWeight = FontWeight.Medium,
            )
            trailing?.invoke()
        }
        Surface(
            shape = PanelShape,
            color = palette.surface,
            border = BorderStroke(1.dp, palette.border),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(modifier = Modifier.fillMaxWidth(), content = content)
        }
    }
}

@Composable
fun CittaHairline() {
    HorizontalDivider(thickness = 1.dp, color = LocalCittaPalette.current.border)
}

/** Quiet matte primary button with crisp 1dp border — zero blinding white or neon fills. */
@Composable
fun CittaPrimaryButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    destructive: Boolean = false,
) {
    val palette = LocalCittaPalette.current
    val bg = when {
        !enabled -> palette.surface
        destructive -> palette.danger.copy(alpha = 0.16f)
        else -> palette.actionBg
    }
    val border = when {
        !enabled -> palette.border
        destructive -> palette.danger.copy(alpha = 0.72f)
        else -> palette.actionBorder
    }
    val fg = when {
        !enabled -> palette.inkMuted
        destructive -> palette.danger
        else -> palette.actionInk
    }
    Box(
        contentAlignment = Alignment.Center,
        modifier = modifier
            .defaultMinSize(minHeight = 44.dp)
            .clip(ControlShape)
            .background(bg)
            .border(1.dp, border, ControlShape)
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 11.dp),
    ) {
        Text(
            text = text,
            color = fg,
            fontSize = 13.sp,
            fontWeight = FontWeight.Medium,
            textAlign = TextAlign.Center,
        )
    }
}

/** Receding flat secondary button on canvas with subtle 1dp rule. */
@Composable
fun CittaSecondaryButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    destructive: Boolean = false,
) {
    val palette = LocalCittaPalette.current
    val borderColor = if (destructive) palette.danger.copy(alpha = 0.55f) else palette.border
    val textColor = when {
        !enabled -> palette.inkMuted
        destructive -> palette.danger
        else -> palette.inkSecondary
    }
    Box(
        contentAlignment = Alignment.Center,
        modifier = modifier
            .defaultMinSize(minHeight = 44.dp)
            .clip(ControlShape)
            .background(Color.Transparent)
            .border(1.dp, borderColor, ControlShape)
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 11.dp),
    ) {
        Text(
            text = text,
            color = textColor,
            fontSize = 13.sp,
            fontWeight = FontWeight.Normal,
            textAlign = TextAlign.Center,
        )
    }
}

/** Single 1dp-framed segmented control (replaces clumsy side-by-side boxed buttons). */
@Composable
fun <T> CittaSegmentedControl(
    options: List<T>,
    selected: T,
    labelOf: (T) -> String,
    onSelect: (T) -> Unit,
    modifier: Modifier = Modifier,
) {
    val palette = LocalCittaPalette.current
    Row(
        modifier = modifier
            .fillMaxWidth()
            .clip(ControlShape)
            .background(palette.canvas)
            .border(1.dp, palette.border, ControlShape)
            .padding(3.dp),
        horizontalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        options.forEach { opt ->
            val isSelected = opt == selected
            val bg by animateColorAsState(
                if (isSelected) palette.surfaceSubtle else Color.Transparent,
                tween(150),
                label = "seg-bg",
            )
            Box(
                contentAlignment = Alignment.Center,
                modifier = Modifier
                    .weight(1f)
                    .defaultMinSize(minHeight = 36.dp)
                    .clip(RoundedCornerShape(4.dp))
                    .background(bg)
                    .then(
                        if (isSelected) Modifier.border(1.dp, palette.borderStrong, RoundedCornerShape(4.dp))
                        else Modifier
                    )
                    .clickable { onSelect(opt) }
                    .padding(horizontal = 10.dp, vertical = 8.dp),
            ) {
                Text(
                    text = labelOf(opt),
                    color = if (isSelected) palette.inkPrimary else palette.inkMuted,
                    fontSize = 12.sp,
                    fontWeight = if (isSelected) FontWeight.Medium else FontWeight.Normal,
                    maxLines = 1,
                )
            }
        }
    }
}

/** Minimal flat text field with label above and crisp 1dp border (no cut-out Material3 outline). */
@Composable
fun CittaFlatInput(
    label: String,
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String = "",
    singleLine: Boolean = true,
    modifier: Modifier = Modifier,
) {
    val palette = LocalCittaPalette.current
    var focused by remember { mutableStateOf(false) }
    val stroke by animateColorAsState(
        if (focused) palette.borderStrong else palette.border,
        tween(150),
        label = "input-border",
    )

    Column(modifier = modifier.fillMaxWidth()) {
        Text(
            text = label,
            color = palette.inkSecondary,
            fontSize = 12.sp,
            fontWeight = FontWeight.Normal,
            modifier = Modifier.padding(bottom = 5.dp),
        )
        Box(
            contentAlignment = Alignment.CenterStart,
            modifier = Modifier
                .fillMaxWidth()
                .defaultMinSize(minHeight = 44.dp)
                .clip(ControlShape)
                .background(palette.canvas)
                .border(1.dp, stroke, ControlShape)
                .padding(horizontal = 12.dp, vertical = 10.dp),
        ) {
            if (value.isEmpty() && placeholder.isNotEmpty()) {
                Text(
                    text = placeholder,
                    color = palette.inkMuted,
                    fontSize = 14.sp,
                    maxLines = if (singleLine) 1 else 3,
                )
            }
            BasicTextField(
                value = value,
                onValueChange = onValueChange,
                singleLine = singleLine,
                textStyle = TextStyle(
                    color = palette.inkPrimary,
                    fontSize = 14.sp,
                    lineHeight = 20.sp,
                ),
                cursorBrush = SolidColor(palette.inkPrimary),
                modifier = Modifier
                    .fillMaxWidth()
                    .onFocusChanged { focused = it.isFocused },
            )
        }
    }
}

/** Sleek 40x22dp minimal toggle switch (replaces oversized stock Material3 switches). */
@Composable
fun CittaToggle(
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    modifier: Modifier = Modifier,
) {
    val palette = LocalCittaPalette.current
    val trackBg by animateColorAsState(
        if (checked) palette.actionBg else palette.canvas,
        tween(160),
        label = "toggle-track",
    )
    val trackBorder by animateColorAsState(
        if (checked) palette.accent else palette.borderStrong,
        tween(160),
        label = "toggle-border",
    )
    val thumbColor by animateColorAsState(
        if (checked) palette.accent else palette.inkMuted,
        tween(160),
        label = "toggle-thumb",
    )
    val thumbOffset by animateDpAsState(
        if (checked) 18.dp else 0.dp,
        tween(160),
        label = "toggle-x",
    )

    Box(
        contentAlignment = Alignment.CenterStart,
        modifier = modifier
            .size(width = 42.dp, height = 24.dp)
            .clip(CircleShape)
            .background(trackBg)
            .border(1.dp, trackBorder, CircleShape)
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
            ) { onCheckedChange(!checked) }
            .padding(3.dp),
    ) {
        Box(
            modifier = Modifier
                .offset(x = thumbOffset)
                .size(16.dp)
                .clip(CircleShape)
                .background(thumbColor),
        )
    }
}

@Composable
fun CittaToggleRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    val palette = LocalCittaPalette.current
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable { onCheckedChange(!checked) }
            .padding(horizontal = 14.dp, vertical = 13.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Column(modifier = Modifier.weight(1f).padding(end = 14.dp)) {
            Text(title, color = palette.inkPrimary, fontSize = 14.sp, fontWeight = FontWeight.Medium)
            Spacer(Modifier.height(2.dp))
            Text(subtitle, color = palette.inkMuted, fontSize = 12.sp, lineHeight = 16.sp)
        }
        CittaToggle(checked = checked, onCheckedChange = onCheckedChange)
    }
}

@Composable
fun CittaInlineBanner(message: String) {
    val palette = LocalCittaPalette.current
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(ControlShape)
            .background(palette.surfaceSubtle)
            .border(1.dp, palette.borderStrong, ControlShape)
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = message,
            color = palette.inkPrimary,
            fontSize = 12.sp,
            lineHeight = 17.sp,
        )
    }
}
