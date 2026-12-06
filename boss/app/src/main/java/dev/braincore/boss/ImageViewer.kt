package dev.braincore.boss

import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.toSize
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import coil.compose.AsyncImage

// Full-screen image viewer: the whole image fits at first; pinch or double-tap to zoom, drag to pan.
// It is a dialog over the current screen, so closing it (×, Back, or a tap while not zoomed) leaves
// the task or card exactly where it was.

internal const val MAX_ZOOM = 8f
internal const val DOUBLE_TAP_ZOOM = 3f

/** Zoom and pan of the viewer. Offset is the image centre's shift from the container centre, in px. */
internal class ZoomState {
    var scale by mutableFloatStateOf(1f)
        private set
    var offset by mutableStateOf(Offset.Zero)
        private set

    fun transform(centroid: Offset, pan: Offset, zoom: Float, size: Size) {
        val (s, o) = zoomed(scale, offset, centroid, pan, zoom, size)
        scale = s; offset = o
    }

    /** Double tap: zoom in on the tapped point, or back to the whole image. */
    fun toggle(tap: Offset, size: Size) {
        if (scale > 1f) reset() else transform(tap, Offset.Zero, DOUBLE_TAP_ZOOM, size)
    }

    fun reset() { scale = 1f; offset = Offset.Zero }
}

/**
 * New scale and offset after a gesture: the content point under [centroid] stays under it while the
 * scale changes by [zoom] (kept within 1..[max]), then the image moves by [pan] and is held so its
 * edges never come inside the screen's.
 */
internal fun zoomed(scale: Float, offset: Offset, centroid: Offset, pan: Offset, zoom: Float, size: Size, max: Float = MAX_ZOOM): Pair<Float, Offset> {
    val s = (scale * zoom).coerceIn(1f, max)
    val c = centroid - Offset(size.width / 2, size.height / 2)
    val o = (offset - c) * (s / scale) + c + pan
    return s to clampOffset(o, s, size)
}

internal fun clampOffset(offset: Offset, scale: Float, size: Size): Offset {
    val mx = size.width * (scale - 1) / 2
    val my = size.height * (scale - 1) / 2
    return Offset(offset.x.coerceIn(-mx, mx), offset.y.coerceIn(-my, my))
}

/** Pinch, double-tap and drag handling around [content], which should fill the box and fit its image. */
@Composable
internal fun Zoomable(state: ZoomState, onDismiss: () -> Unit, modifier: Modifier = Modifier, content: @Composable BoxScope.() -> Unit) {
    var size by remember { mutableStateOf(Size.Zero) }
    Box(
        modifier
            .onSizeChanged { size = it.toSize() }
            .pointerInput(Unit) {
                detectTapGestures(
                    onDoubleTap = { state.toggle(it, size) },
                    onTap = { if (state.scale <= 1f) onDismiss() },
                )
            }
            .pointerInput(Unit) {
                detectTransformGestures { centroid, pan, zoom, _ -> state.transform(centroid, pan, zoom, size) }
            },
    ) {
        Box(
            Modifier.fillMaxSize().graphicsLayer {
                scaleX = state.scale; scaleY = state.scale
                translationX = state.offset.x; translationY = state.offset.y
            },
            content = content,
        )
    }
}

/** The viewer's full-screen frame: black backdrop, zoomable [content], a close button on top. */
@Composable
internal fun ImageViewerFrame(onDismiss: () -> Unit, state: ZoomState = remember { ZoomState() }, content: @Composable BoxScope.() -> Unit) {
    Box(Modifier.fillMaxSize().background(Color.Black)) {
        Zoomable(state, onDismiss, Modifier.fillMaxSize(), content)
        IconButton(onClick = onDismiss, modifier = Modifier.align(Alignment.TopEnd).safeDrawingPadding().padding(8.dp).background(Color.Black.copy(alpha = 0.5f), CircleShape)) {
            Icon(Icons.Default.Close, "Close image", tint = Color.White)
        }
    }
}

@Composable
fun ImageViewer(url: String, alt: String, onDismiss: () -> Unit) {
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        ImageViewerFrame(onDismiss) {
            AsyncImage(model = url, contentDescription = alt, contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
        }
    }
}
