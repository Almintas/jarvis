package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NotesCommandsTest {

    @Test
    fun note() {
        assertEquals(NotesCommand.AddNote("rytoj skambinti Tomui"), NotesCommands.parse("Jarvis, užsirašyk, kad rytoj skambinti Tomui"))
        assertEquals(NotesCommand.ReadNotes, NotesCommands.parse("kokie mano užrašai"))
    }

    @Test
    fun shoppingList() {
        assertEquals(
            NotesCommand.AddItems("pirkinių", listOf("pieną", "duoną")),
            NotesCommands.parse("pridėk pieną ir duoną į pirkinių sąrašą"),
        )
        assertEquals(
            NotesCommand.AddItems("pirkinių", listOf("sūrį", "kiaušinius", "obuolius")),
            NotesCommands.parse("Jarvis, į pirkinių sąrašą įdėk sūrį, kiaušinius ir obuolius"),
        )
        assertEquals(NotesCommand.Show("pirkinių"), NotesCommands.parse("kas pirkinių sąraše"))
        assertEquals(NotesCommand.RemoveItems("pirkinių", listOf("pieną")), NotesCommands.parse("išbrauk pieną iš pirkinių sąrašo"))
        assertEquals(NotesCommand.AddItems("pirkinių", listOf("bananų")), NotesCommands.parse("reikia nupirkti bananų"))
        assertEquals(NotesCommand.RemoveItems("pirkinių", listOf("pieno")), NotesCommands.parse("nupirkau pieno"))
        assertEquals(NotesCommand.AddItems("filmų", listOf("Matricą")), NotesCommands.parse("įrašyk Matricą į filmų sąrašą"))
    }

    @Test
    fun notNotes() {
        assertNull(NotesCommands.parse("paleisk Raid"))
        assertNull(NotesCommands.parse("kas yra sąrašas Python kalboje"))
        assertNull(NotesCommands.parse("koks oras"))
    }

    @Test
    fun listKeysAndWordForms() {
        assertEquals("pirkiniu", NotesCommands.key("parduotuvės"))
        assertEquals(NotesCommands.key("pirkinių"), NotesCommands.key("Pirkinių"))
        assertTrue(NotesCommands.same("pieną", "pienas"))
        assertTrue(NotesCommands.same("duonos", "duona"))
        assertFalse(NotesCommands.same("pieną", "pipirai"))
        assertEquals("pienas, duona ir sūris", NotesCommands.join(listOf("pienas", "duona", "sūris")))
    }
}
