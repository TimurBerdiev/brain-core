package dev.braincore.boss

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import androidx.activity.ComponentActivity
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.test.click
import androidx.compose.ui.test.doubleClick
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.pinch
import androidx.compose.ui.test.swipe
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

class ZoomMathTest {
    // Offset equality is bitwise, so -0.0 != 0.0; compare the numbers.
    private fun assertNear(expected: Offset, actual: Offset) {
        assertEquals(expected.x, actual.x, 0.01f)
        assertEquals(expected.y, actual.y, 0.01f)
    }

    private val size = Size(1000f, 2000f)
    private val center = Offset(500f, 1000f)

    @Test fun pinchKeepsThePointUnderTheFingers() {
        val (s, o) = zoomed(1f, Offset.Zero, Offset(700f, 1200f), Offset.Zero, 2f, size)
        assertEquals(2f, s)
        // Content point at (200, 200) from the centre is drawn at 2 * (200, 200) + o, i.e. still (700, 1200).
        assertNear(Offset(700f, 1200f), Offset(200f, 200f) * s + o + center)
    }

    @Test fun zoomStaysBetweenWholeImageAndMax() {
        assertEquals(1f, zoomed(1f, Offset.Zero, center, Offset.Zero, 0.3f, size).first)
        assertEquals(MAX_ZOOM, zoomed(6f, Offset.Zero, center, Offset.Zero, 4f, size).first)
    }

    @Test fun panStopsAtTheImageEdges() {
        assertNear(Offset.Zero, zoomed(1f, Offset.Zero, center, Offset(300f, -300f), 1f, size).second)
        assertNear(Offset(500f, -1000f), zoomed(2f, Offset.Zero, center, Offset(900f, -5000f), 1f, size).second)
    }

    @Test fun doubleTapZoomsInThenBackToWhole() {
        val z = ZoomState()
        z.toggle(Offset(100f, 100f), size)
        assertEquals(DOUBLE_TAP_ZOOM, z.scale)
        z.toggle(Offset(100f, 100f), size)
        assertEquals(1f, z.scale)
        assertNear(Offset.Zero, z.offset)
    }
}

/** The viewer with a screenshot full of small text: starts whole, pinch and double-tap zoom, tap or × closes. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w400dp-h880dp-xxhdpi", application = android.app.Application::class)
class ImageViewerTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()

    private fun screenshot(): Bitmap {
        val b = Bitmap.createBitmap(1080, 1920, Bitmap.Config.ARGB_8888)
        val c = Canvas(b)
        c.drawColor(android.graphics.Color.WHITE)
        val p = Paint().apply { color = android.graphics.Color.DKGRAY; textSize = 18f; isAntiAlias = true }
        for (row in 0 until 80) c.drawText("Row $row: tiny log text that needs a closer look, status ok, 12.3 ms", 24f, 40f + row * 23f, p)
        p.apply { color = android.graphics.Color.RED; textSize = 64f }
        c.drawText("Sample screenshot", 24f, 1880f, p)
        return b
    }

    private fun save(name: String) {
        val view = rule.activity.window.decorView
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        view.draw(Canvas(bitmap))
        File("build/screens/$name.png").apply { parentFile?.mkdirs() }.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun showViewer(state: ZoomState, onDismiss: () -> Unit) {
        val image = screenshot().asImageBitmap()
        rule.setContent {
            BossTheme(dark = false) {
                ImageViewerFrame(onDismiss, state) {
                    Image(image, "Sample screenshot", contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
                }
            }
        }
        rule.waitForIdle()
    }

    @Test fun pinchZoomsAndDragPans() {
        val state = ZoomState()
        showViewer(state) {}
        assertEquals(1f, state.scale)
        save("image-viewer")
        rule.onRoot().performTouchInput {
            pinch(center - Offset(20f, 20f), center - Offset(250f, 250f), center + Offset(20f, 20f), center + Offset(250f, 250f))
        }
        rule.waitForIdle()
        assertTrue("pinch zooms in: ${state.scale}", state.scale > 2f)
        val before = state.offset
        rule.onRoot().performTouchInput { swipe(center, center + Offset(150f, 150f)) }
        rule.waitForIdle()
        assertTrue("drag pans: $before -> ${state.offset}", state.offset.x > before.x && state.offset.y > before.y)
        save("image-viewer-zoomed")
    }

    /** A single tap counts only once the double-tap window has passed. */
    private fun tap() {
        rule.mainClock.advanceTimeBy(1000)
        rule.onRoot().performTouchInput { click(center) }
        rule.mainClock.advanceTimeBy(1000)
        rule.waitForIdle()
    }

    @Test fun doubleTapZoomsAndTapWhenWholeCloses() {
        val state = ZoomState()
        var closed by mutableStateOf(false)
        showViewer(state) { closed = true }
        rule.onRoot().performTouchInput { doubleClick(Offset(100f, 100f)) }
        rule.waitForIdle()
        assertEquals(DOUBLE_TAP_ZOOM, state.scale)
        tap()
        assertFalse("a tap while zoomed keeps the viewer open", closed)
        rule.onRoot().performTouchInput { doubleClick(center) }
        rule.waitForIdle()
        assertEquals(1f, state.scale)
        tap()
        assertTrue(closed)
    }

    @Test fun closeButtonCloses() {
        var closed = false
        showViewer(ZoomState()) { closed = true }
        rule.onNodeWithContentDescription("Close image").performClick()
        rule.waitForIdle()
        assertTrue(closed)
    }
}
