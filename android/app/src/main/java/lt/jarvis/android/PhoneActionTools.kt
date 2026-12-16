package lt.jarvis.android

import org.json.JSONArray
import org.json.JSONObject

/**
 * Telefono veiksmų aprašai AI įrankiams (JSON Schema). Tas pats sąrašas tinka ir Gemini
 * (functionDeclarations), ir Claude (tools). Vykdo PhoneExtras.run.
 */
object PhoneActionTools {

    private fun str(description: String) = JSONObject().put("type", "string").put("description", description)

    private fun enum(description: String, vararg values: String) =
        JSONObject().put("type", "string").put("description", description).put("enum", JSONArray(values.toList()))

    private fun fn(name: String, description: String, properties: JSONObject = JSONObject(), vararg required: String) =
        JSONObject()
            .put("name", name)
            .put("description", description)
            .put(
                "parameters",
                JSONObject().put("type", "object").put("properties", properties).apply {
                    if (required.isNotEmpty()) put("required", JSONArray(required.toList()))
                },
            )

    val DECLARATIONS: List<JSONObject> = listOf(
        fn(
            "set_reminder",
            "Priminimas konkrečiu laiku (pvz. rytoj 9:00, penktadienį 18:30). Telefonas suskambės ir pasakys tekstą, " +
                "net jei Jarvis išjungtas. Laikmačiams „po N minučių“ naudok set_timer.",
            JSONObject()
                .put("datetime", str("Vietos laikas formatu YYYY-MM-DDTHH:MM"))
                .put("text", str("Ką priminti, pvz. „paskambinti mamai“")),
            "datetime", "text",
        ),
        fn("list_reminders", "Telefono priminimų ir laikmačių sąrašas."),
        fn(
            "cancel_reminders", "Atšaukia artimiausią priminimą ar laikmatį, arba visus.",
            JSONObject().put("all", JSONObject().put("type", "boolean").put("description", "true – atšaukti visus")),
        ),
        fn(
            "calendar", "Telefono kalendoriaus (Google, Samsung) įvykiai.",
            JSONObject().put("range", enum("Kurią dieną: today, tomorrow, week (7 dienos), next (kitas susitikimas)",
                "today", "tomorrow", "week", "next")),
            "range",
        ),
        fn("phone_battery", "Telefono baterijos lygis ir ar kraunasi."),
        fn(
            "media_control", "Muzikos valdymas telefone (Spotify, YouTube Music ir kt.): groti, pauzė, kita, ankstesnė daina.",
            JSONObject().put("action", enum("Veiksmas", "play", "pause", "next", "previous")),
            "action",
        ),
        fn(
            "play_music", "Paleidžia dainą, atlikėją ar grojaraštį telefone.",
            JSONObject()
                .put("query", str("Ką groti, pvz. „Imagine Dragons Believer“"))
                .put("app", enum("Programa; any – kas įdiegta (pirmiausia Spotify)", "spotify", "youtube", "any")),
            "query",
        ),
        fn(
            "navigate", "Įjungia navigaciją Google Maps į nurodytą vietą.",
            JSONObject().put("destination", str("Adresas ar vieta, pvz. „Akropolis Vilnius“")),
            "destination",
        ),
        fn(
            "set_alarm", "Žadintuvas telefono laikrodžio programoje.",
            JSONObject()
                .put("hour", JSONObject().put("type", "integer").put("description", "0–23"))
                .put("minute", JSONObject().put("type", "integer").put("description", "0–59")),
            "hour",
        ),
        fn(
            "open_app", "Atidaro programą telefone pagal pavadinimą.",
            JSONObject().put("name", str("Programos pavadinimas, pvz. „Spotify“, „Kamera“")),
            "name",
        ),
        fn("add_note", "Užsirašo užrašą (sinchronizuojama su kompiuteriu).", JSONObject().put("text", str("Užrašo tekstas")), "text"),
        fn(
            "add_to_list", "Įrašo dalykus į sąrašą (numatytas – pirkinių).",
            JSONObject()
                .put("list", str("Sąrašo pavadinimas kilmininku, pvz. „pirkinių“"))
                .put("items", JSONObject().put("type", "array").put("items", JSONObject().put("type", "string"))),
            "items",
        ),
        fn("read_list", "Perskaito sąrašą.", JSONObject().put("list", str("Sąrašo pavadinimas kilmininku, pvz. „pirkinių“"))),
        fn("read_notes", "Paskutiniai užrašai."),
        fn(
            "remember", "Įsimena faktą apie vartotoją visam laikui (pageidavimai, vardai, įpročiai).",
            JSONObject().put("fact", str("Trumpas faktas trečiuoju asmeniu, pvz. „Mėgsta Imagine Dragons“")),
            "fact",
        ),
        fn("forget", "Pamiršta faktą apie vartotoją.", JSONObject().put("fact", str("Ką pamiršti")), "fact"),
        fn(
            "research_in_claude",
            "Atidaro Claude programėlę telefone su klausimu ilgam tyrimui (palyginimai, pirkimo sprendimai, išsamus " +
                "tyrimas su šaltiniais). Naudok, kai vartotojas prašo ištirti ar paieškoti išsamiai, ar paminėja Claude; " +
                "trumpiems faktams atsakyk pats.",
            JSONObject().put("query", str("Išsamus klausimas lietuviškai, kaip jį užduotų vartotojas")),
            "query",
        ),
    )

    /** Laikmatis Claude'ui (Gemini jį turi savo sąraše kartu su orais). */
    val TIMER: JSONObject = fn(
        "set_timer", "Laikmatis arba priminimas po nurodyto laiko: telefonas suskambės ir pasakys priminimą.",
        JSONObject()
            .put("seconds", JSONObject().put("type", "integer").put("description", "Po kiek sekundžių"))
            .put("reminder", str("Ką priminti, pvz. „išjungti orkaitę“. Tuščia – paprastas laikmatis.")),
        "seconds",
    )
}
