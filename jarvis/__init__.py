"""Jarvis.

HTTPS sertifikatai tikrinami per Windows sertifikatų saugyklą (truststore), o ne tik per certifi.
Antivirusinės (pvz. AVG/Avast „Web Shield“) perima HTTPS ryšius ir pasirašo juos savo šakniniu
sertifikatu, kurį žino tik Windows. Be šito edge-tts balsas (speech.platform.bing.com) ir kiti
ryšiai lūžta su CERTIFICATE_VERIFY_FAILED. Turi įvykti prieš importuojant edge_tts ir kt., nes jie
SSL kontekstą susikuria importuojami.
"""

try:
    import truststore

    truststore.inject_into_ssl()
except Exception:  # paketo nėra ar nepalaikoma sistema: lieka įprastas certifi tikrinimas
    pass
