package lk.ac.mrt.cs4473.contextsense

import android.app.NotificationManager
import android.content.Context
import android.media.AudioManager

/**
 * "Own twist": a context-aware sound mode.
 *
 *  - SILENCE: after [requiredWindows] consecutive DESK windows the ringer is switched to
 *    silent (or vibrate if Do-Not-Disturb access is missing).
 *  - RESTORE (optional, [restoreEnabled]): after [restoreWindows] consecutive non-DESK
 *    windows (phone picked up / carried) the ringer mode that was active BEFORE we
 *    silenced it is restored. Requiring 2 windows (~4 s) stops the ringer from flapping
 *    when a single window is misclassified (e.g. the desk is bumped).
 *
 * Safety rules:
 *  - We only restore a change WE made. If the phone was already silent, or the user changed
 *    the ringer by hand after we silenced it, we leave it alone (and log why).
 *  - When the session stops while we still hold the phone silent, [onSessionEnd] restores it,
 *    so the user is never left with a silenced phone after the app stops.
 *
 * Platform restriction: since Android 7 switching to or from RINGER_MODE_SILENT needs the user
 * to grant "Do Not Disturb access" (NotificationManager.isNotificationPolicyAccessGranted).
 * Without it we use VIBRATE, and a SecurityException is caught and logged.
 */
class SilentModeController(
    context: Context,
    private val requiredWindows: Int,
    private val restoreEnabled: Boolean,
    private val restoreWindows: Int = 2,
    private val log: (event: String, detail: String) -> Unit
) {
    private val audio = context.getSystemService(AudioManager::class.java)
    private val nm = context.getSystemService(NotificationManager::class.java)

    private var deskRun = 0            // consecutive DESK windows
    private var otherRun = 0           // consecutive non-DESK windows
    private var firedThisStreak = false

    private var changedByUs = false    // true while the ringer is in a mode WE set
    private var previousMode = AudioManager.RINGER_MODE_NORMAL
    private var modeWeSet = AudioManager.RINGER_MODE_SILENT

    /** Called once per window with the predicted context. */
    fun onPrediction(pred: PhoneContext, windowIndex: Int) {
        if (pred == PhoneContext.UNKNOWN) return          // invalid window: no decision
        if (pred == PhoneContext.DESK) {
            deskRun++
            otherRun = 0
            if (!firedThisStreak && deskRun >= requiredWindows) {
                firedThisStreak = true
                silence(windowIndex)
            }
        } else {
            deskRun = 0
            otherRun++
            if (otherRun >= restoreWindows) {
                firedThisStreak = false                  // re-arm for the next time on the desk
                if (changedByUs && restoreEnabled) restore(windowIndex, "picked_up")
                if (!restoreEnabled) changedByUs = false // proposal behaviour: keep current mode
            }
        }
    }

    /** Called when the session stops: never leave the phone silenced by us. */
    fun onSessionEnd() {
        if (changedByUs && restoreEnabled) restore(-1, "session_end")
    }

    private fun silence(windowIndex: Int) {
        val before = audio.ringerMode
        if (before == AudioManager.RINGER_MODE_SILENT) {
            log("silent_already", "window=$windowIndex")
            return
        }
        val target = if (nm.isNotificationPolicyAccessGranted) AudioManager.RINGER_MODE_SILENT
                     else AudioManager.RINGER_MODE_VIBRATE
        if (before == target) {                          // e.g. already on vibrate, no DND access
            log("vibrate_already_no_dnd_access", "window=$windowIndex")
            return
        }
        try {
            audio.ringerMode = target
            previousMode = before
            modeWeSet = audio.ringerMode
            changedByUs = true
            val ev = if (target == AudioManager.RINGER_MODE_SILENT) "silent_set" else "vibrate_set_no_dnd_access"
            log(ev, "window=$windowIndex;from=${name(before)};to=${name(modeWeSet)}")
        } catch (e: SecurityException) {
            log("silent_failed", "window=$windowIndex;error=${e.message}")
        }
    }

    private fun restore(windowIndex: Int, reason: String) {
        changedByUs = false
        val current = audio.ringerMode
        if (current != modeWeSet) {
            // The user changed the sound mode by hand while on the desk: respect it.
            log("restore_skipped_user_changed", "window=$windowIndex;reason=$reason;current=${name(current)}")
            return
        }
        try {
            audio.ringerMode = previousMode
            log("restore_set", "window=$windowIndex;reason=$reason;from=${name(current)};to=${name(audio.ringerMode)}")
        } catch (e: SecurityException) {
            log("restore_failed", "window=$windowIndex;reason=$reason;error=${e.message}")
        }
    }

    private fun name(m: Int) = when (m) {
        AudioManager.RINGER_MODE_SILENT -> "silent"
        AudioManager.RINGER_MODE_VIBRATE -> "vibrate"
        AudioManager.RINGER_MODE_NORMAL -> "normal"
        else -> m.toString()
    }
}
