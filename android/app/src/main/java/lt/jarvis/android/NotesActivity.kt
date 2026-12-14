package lt.jarvis.android

import android.graphics.Paint
import android.os.Bundle
import android.text.InputType
import android.util.TypedValue
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/**
 * Užrašai ir sąrašai telefone: tie patys kaip kompiuteryje („Jarvis, pridėk pieną į pirkinių sąrašą“).
 * Paspaudus dalyką jis pažymimas nupirktu, ilgai palaikius – ištrinamas. Veikia ir be ryšio:
 * pakeitimai nusiunčiami kompiuteriui, kai jis vėl pasiekiamas.
 */
class NotesActivity : AppCompatActivity() {
    private lateinit var prefs: Prefs
    private lateinit var content: LinearLayout
    private lateinit var status: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            fitsSystemWindows = true
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        root.addView(TextView(this).apply {
            text = "Užrašai ir sąrašai"
            setTextColor(ACCENT)
            textSize = 20f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
        })
        status = TextView(this).apply {
            textSize = 12f
            setTextColor(MUTED)
            setPadding(0, dp(2), 0, dp(8))
        }
        root.addView(status)
        content = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(ScrollView(this).apply { addView(content) },
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        setContentView(root)
        render()
    }

    override fun onResume() {
        super.onResume()
        sync()
    }

    /** Siunčia pakeitimus ir parsisiunčia naujausius sąrašus (fone). */
    private fun sync() {
        if (!prefs.isConfigured) {
            status.text = "Kompiuteris nenustatytas: sąrašai saugomi tik telefone."
            return
        }
        status.text = "Sinchronizuojama..."
        lifecycleScope.launch {
            val error = withContext(Dispatchers.IO) {
                runCatching { PhoneNotes.sync(prefs, JarvisApi(prefs.serverUrl, prefs.token)) }.exceptionOrNull()
            }
            status.text = if (error == null) "Sutampa su kompiuteriu." else
                "Kompiuteris nepasiekiamas: pakeitimai bus nusiųsti vėliau (${PhoneNotes.pendingCount(prefs)})."
            render()
        }
    }

    private fun change(op: JSONObject) {
        PhoneNotes.queue(prefs, op)
        render()
        sync()
    }

    private fun render() {
        content.removeAllViews()
        val lists = PhoneNotes.lists(prefs)
        for (list in lists) addList(list)
        if (lists.none { NotesCommands.key(it.name) == NotesCommands.key(NotesCommands.DEFAULT_LIST) }) {
            addList(NoteListView(NotesCommands.DEFAULT_LIST, emptyList()))
        }
        addNewListRow()
        addNotes(PhoneNotes.notes(prefs))
    }

    private fun card(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setBackgroundResource(R.drawable.bg_card)
        setPadding(dp(14), dp(10), dp(14), dp(10))
        layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            .apply { bottomMargin = dp(12) }
    }

    private fun header(text: String) = TextView(this).apply {
        this.text = text
        setTextColor(ACCENT)
        textSize = 16f
        setTypeface(typeface, android.graphics.Typeface.BOLD)
    }

    private fun addList(list: NoteListView) {
        val box = card()
        val open = list.items.count { !it.done }
        box.addView(header("${list.name.replaceFirstChar { it.uppercase() }} sąrašas ($open)"))
        for (item in list.items) {
            box.addView(CheckBox(this).apply {
                text = item.text
                isChecked = item.done
                setTextColor(if (item.done) MUTED else TEXT)
                paintFlags = if (item.done) paintFlags or Paint.STRIKE_THRU_TEXT_FLAG else paintFlags and Paint.STRIKE_THRU_TEXT_FLAG.inv()
                setOnClickListener {
                    change(JSONObject().put("op", "list_check").put("list", list.name).put("text", item.text).put("done", !item.done))
                }
                setOnLongClickListener {
                    change(JSONObject().put("op", "list_remove").put("list", list.name).put("items", JSONArray(listOf(item.text))))
                    Toast.makeText(this@NotesActivity, "Ištrinta: ${item.text}", Toast.LENGTH_SHORT).show()
                    true
                }
            })
        }
        box.addView(inputRow("Pridėti (pvz. pienas, duona)") { text ->
            val items = NotesCommands.split(text.replace(",", " ir ").split(Regex("\\s+"))
                .map { it to HomeCommands.plain(it) }.filter { it.second.isNotEmpty() })
            if (items.isNotEmpty()) {
                change(JSONObject().put("op", "list_add").put("list", list.name).put("items", JSONArray(items)))
            }
        })
        if (list.items.any { it.done }) {
            box.addView(smallButton("Išvalyti pažymėtus") {
                change(JSONObject().put("op", "list_clear_done").put("list", list.name))
            })
        }
        content.addView(box)
    }

    private fun addNewListRow() {
        val box = card()
        box.addView(inputRow("Naujas sąrašas (pvz. filmų, darbų)") { name ->
            change(JSONObject().put("op", "list_create").put("list", name.trim().lowercase()))
        })
        content.addView(box)
    }

    private fun addNotes(notes: List<NoteView>) {
        val box = card()
        box.addView(header("Užrašai (${notes.size})"))
        for (note in notes.reversed()) {
            box.addView(TextView(this).apply {
                text = "• ${note.text}"
                setTextColor(TEXT)
                textSize = 15f
                setPadding(0, dp(6), 0, dp(6))
                if (note.id > 0) {
                    setOnLongClickListener {
                        change(JSONObject().put("op", "note_delete").put("id", note.id))
                        Toast.makeText(this@NotesActivity, "Užrašas ištrintas", Toast.LENGTH_SHORT).show()
                        true
                    }
                }
            })
        }
        if (notes.isEmpty()) {
            box.addView(TextView(this).apply {
                text = "Sakykite „Jarvis, užsirašyk ...“ arba įrašykite čia."
                setTextColor(MUTED)
            })
        }
        box.addView(inputRow("Naujas užrašas") { text ->
            change(JSONObject().put("op", "note_add").put("text", text))
        })
        content.addView(box)
    }

    private fun inputRow(hint: String, onAdd: (String) -> Unit): View {
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val input = EditText(this).apply {
            this.hint = hint
            setTextColor(TEXT)
            textSize = 15f
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            imeOptions = EditorInfo.IME_ACTION_DONE
        }
        val submit = {
            val text = input.text.toString().trim()
            if (text.isNotEmpty()) {
                input.setText("")
                onAdd(text)
            }
        }
        input.setOnEditorActionListener { _, action, event ->
            if (action == EditorInfo.IME_ACTION_DONE || event?.keyCode == KeyEvent.KEYCODE_ENTER) {
                submit()
                true
            } else {
                false
            }
        }
        row.addView(input, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        row.addView(smallButton("+") { submit() })
        return row
    }

    private fun smallButton(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setTextColor(TEXT)
        setBackgroundResource(R.drawable.bg_pill)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
        minWidth = dp(48)
        setOnClickListener { onClick() }
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    companion object {
        private const val ACCENT = 0xFF4FD8FF.toInt()
        private const val TEXT = 0xFFD6ECFF.toInt()
        private const val MUTED = 0xFF5A7A99.toInt()
    }
}
