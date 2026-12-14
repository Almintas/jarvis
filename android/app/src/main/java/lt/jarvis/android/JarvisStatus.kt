package lt.jarvis.android

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

enum class Phase(val label: String) {
    OFF("Išjungta"),
    WAITING("Laukiu"),
    LISTENING("Klausausi..."),
    THINKING("Galvoju..."),
    SPEAKING("Kalbu..."),
}

data class Status(
    val phase: Phase = Phase.OFF,
    val heard: String = "",
    val reply: String = "",
    val error: String = "",
    val score: Float = 0f,
    /** Kompiuterio serveris pasiekiamas. Jei ne, Jarvis veikia vien telefone. */
    val laptop: Boolean = true,
)

/** Bendra būsena tarp fono paslaugos ir ekrano. */
object JarvisStatus {
    private val _state = MutableStateFlow(Status())
    val state: StateFlow<Status> = _state

    fun update(change: (Status) -> Status) {
        while (true) {
            val old = _state.value
            if (_state.compareAndSet(old, change(old))) return
        }
    }
}
