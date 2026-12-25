package lt.jarvis.android

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import kotlin.math.max

/** Įrašo savininko „Hey Jarvis“ pavyzdžius iš mikrofono. Garsas lieka telefone ir neišsaugomas, tik jo požymiai. */
object WakeEnroller {
    private const val MAX_CHUNKS = 120 * 1000 / 80 // 2 min.

    /**
     * Kviečiama fono gijoje, kai klausymo paslauga mikrofono nenaudoja.
     * @return pavyzdžiai arba null, jei nutraukta ar baigėsi laikas.
     */
    @SuppressLint("MissingPermission") // leidimą patikrina SettingsActivity
    fun record(context: Context, cancelled: () -> Boolean, show: (String) -> Unit): WakeVoice? {
        val chunk = ShortArray(WakeWordDetector.CHUNK)
        val minBuf = AudioRecord.getMinBufferSize(
            WakeWordDetector.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
        )
        val enrollment = WakeEnrollment()
        return WakeWordDetector(context).use { detector ->
            // Tas pats šaltinis kaip klausantis: kitoks apdorojimas pakeistų požymius
            val recorder = AudioRecord(
                MediaRecorder.AudioSource.VOICE_RECOGNITION, WakeWordDetector.SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                max(minBuf, WakeWordDetector.CHUNK * 2 * 25),
            )
            try {
                check(recorder.state == AudioRecord.STATE_INITIALIZED) { "nepavyko įjungti mikrofono" }
                recorder.startRecording()
                var shown = ""
                repeat(MAX_CHUNKS) {
                    var off = 0
                    while (off < chunk.size) {
                        if (cancelled()) return null
                        val n = recorder.read(chunk, off, chunk.size - off)
                        check(n >= 0) { "mikrofono klaida ($n)" }
                        off += n
                    }
                    detector.process(chunk)
                    enrollment.feed(detector.lastEmbedding, CommandRecorder.rms(chunk))
                    enrollment.result?.let { return it }
                    val text = prompt(enrollment)
                    if (text != shown) {
                        shown = text
                        show(text)
                    }
                }
                null
            } finally {
                runCatching { recorder.stop() }
                recorder.release()
            }
        }
    }

    private fun prompt(e: WakeEnrollment): String {
        val ask = when (e.step) {
            WakeEnrollment.Step.QUIET -> "Akimirką patylėk…"
            WakeEnrollment.Step.NAME ->
                "Pasakyk „Hey Jarvis“ taip, kaip sakai visada (${e.collected + 1} iš ${WakeEnrollment.SAMPLES})"
            WakeEnrollment.Step.SENTENCE -> "Dabar pasakyk bet kokį ilgesnį sakinį be vardo, pvz. ką šiandien veikei"
            WakeEnrollment.Step.DONE -> "Paruošta"
        }
        return if (e.problem.isEmpty()) ask else "${e.problem}\n$ask"
    }
}
