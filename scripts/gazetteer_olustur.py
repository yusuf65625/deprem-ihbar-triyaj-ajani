"""Gazetteer verisini (data/gazetteer.json) üretir. Proje kökünden çalıştırın: python scripts/gazetteer_olustur.py"""
import json
# (ilçe, enlem, boylam) — ilçe merkezlerinin YAKLAŞIK koordinatları (2 ondalık, ~1 km)
ILCELER = {
 "Hatay": [("Altınözü",36.11,36.25),("Antakya",36.20,36.16),("Arsuz",36.41,35.89),("Belen",36.49,36.20),("Defne",36.18,36.13),("Dörtyol",36.84,36.23),("Erzin",36.95,36.20),("Hassa",36.80,36.52),("İskenderun",36.59,36.17),("Kırıkhan",36.50,36.36),("Kumlu",36.37,36.46),("Payas",36.76,36.21),("Reyhanlı",36.27,36.57),("Samandağ",36.08,35.98),("Yayladağı",35.90,36.06)],
 "Kahramanmaraş": [("Afşin",38.25,36.92),("Andırın",37.58,36.35),("Çağlayancerit",37.75,37.29),("Dulkadiroğlu",37.57,36.95),("Ekinözü",38.06,37.19),("Elbistan",38.21,37.20),("Göksun",38.02,36.50),("Nurhak",37.97,37.44),("Onikişubat",37.59,36.90),("Pazarcık",37.49,37.29),("Türkoğlu",37.38,36.85)],
 "Adıyaman": [("Merkez",37.76,38.28),("Besni",37.69,37.86),("Çelikhan",38.03,38.24),("Gerger",38.03,39.03),("Gölbaşı",37.78,37.64),("Kahta",37.78,38.62),("Samsat",37.58,38.48),("Sincik",38.03,38.62),("Tut",37.80,37.91)],
 "Malatya": [("Akçadağ",38.34,37.97),("Arapgir",39.04,38.50),("Arguvan",38.78,38.26),("Battalgazi",38.40,38.36),("Darende",38.55,37.50),("Doğanşehir",38.09,37.88),("Doğanyol",38.31,38.75),("Hekimhan",38.82,37.93),("Kale",38.40,38.75),("Kuluncak",38.88,37.67),("Pütürge",38.20,38.87),("Yazıhan",38.60,38.18),("Yeşilyurt",38.30,38.25)],
 "Gaziantep": [("Araban",37.43,37.69),("İslahiye",37.03,36.63),("Karkamış",36.83,38.00),("Nizip",37.01,37.79),("Nurdağı",37.18,36.74),("Oğuzeli",36.96,37.51),("Şahinbey",37.05,37.37),("Şehitkamil",37.08,37.36),("Yavuzeli",37.32,37.57)],
 "Osmaniye": [("Bahçe",37.20,36.58),("Düziçi",37.24,36.45),("Hasanbeyli",37.13,36.56),("Kadirli",37.37,36.10),("Merkez",37.07,36.25),("Sumbas",37.45,36.03),("Toprakkale",37.07,36.15)],
 "Adana": [("Aladağ",37.55,35.40),("Ceyhan",37.03,35.82),("Çukurova",37.04,35.29),("Feke",37.82,35.91),("İmamoğlu",37.27,35.66),("Karaisalı",37.26,35.06),("Karataş",36.57,35.38),("Kozan",37.45,35.82),("Pozantı",37.43,34.87),("Saimbeyli",37.99,36.09),("Sarıçam",37.05,35.43),("Seyhan",36.99,35.32),("Tufanbeyli",38.26,36.22),("Yumurtalık",36.77,35.79),("Yüreğir",36.99,35.36)],
 "Kilis": [("Elbeyli",36.68,37.47),("Merkez",36.72,37.12),("Musabeyli",36.88,36.92),("Polateli",36.84,37.15)],
 "Diyarbakır": [("Bağlar",37.91,40.20),("Bismil",37.85,40.66),("Çermik",38.13,39.45),("Çınar",37.72,40.41),("Çüngüş",38.21,39.29),("Dicle",38.37,40.07),("Eğil",38.26,40.08),("Ergani",38.27,39.76),("Hani",38.41,40.39),("Hazro",38.25,40.78),("Kayapınar",37.94,40.17),("Kocaköy",38.29,40.50),("Kulp",38.50,41.01),("Lice",38.46,40.65),("Silvan",38.14,41.00),("Sur",37.91,40.24),("Yenişehir",37.93,40.21)],
 "Elazığ": [("Ağın",38.94,38.71),("Alacakaya",38.47,39.86),("Arıcak",38.56,40.14),("Baskil",38.57,38.82),("Karakoçan",38.96,40.04),("Keban",38.80,38.74),("Kovancılar",38.72,39.86),("Maden",38.39,39.67),("Merkez",38.67,39.22),("Palu",38.69,39.93),("Sivrice",38.45,39.31)],
 "Şanlıurfa": [("Akçakale",36.71,38.95),("Birecik",37.03,37.98),("Bozova",37.36,38.52),("Ceylanpınar",36.85,40.05),("Eyyübiye",37.15,38.79),("Halfeti",37.25,37.87),("Haliliye",37.17,38.80),("Harran",36.86,39.03),("Hilvan",37.59,38.96),("Karaköprü",37.19,38.79),("Siverek",37.75,39.32),("Suruç",36.98,38.42),("Viranşehir",37.23,39.76)],
}
# Derlenmiş mahalle alt kümesi (en çok ihbar gelen ilçeler). Tam liste için
# scripts/gazetteer_genislet.py ile CSV (il,ilce,mahalle) eklenebilir.
MAHALLELER = {
 ("Hatay","Antakya"): ["Odabaşı","Cumhuriyet","Ekinci","Gazi","General Şükrü Kanatlı","Kışlasaray","Cebrail","Akevler","Ürgenpaşa","Emek","Anayazı","Akasya","Haraparası","Saraykent","Kuyulu","Esentepe","Serinyol"],
 ("Hatay","Defne"): ["Harbiye","Samankaya","Çekmece","Gümüşgöze","Sümerler"],
 ("Hatay","İskenderun"): ["Numune","Sakarya","Karahüseyinli","Kurtuluş","İsmet İnönü","Karayılan","Cumhuriyet","Denizciler","Modernevler"],
 ("Hatay","Kırıkhan"): ["Mimar Sinan","Özyörük"],
 ("Hatay","Arsuz"): ["Nardüzü","Pirinçlik"],
 ("Hatay","Dörtyol"): ["Numune Evler","Kuzuculu","Yeşilköy"],
 ("Hatay","Yayladağı"): ["Sebenoba"],
 ("Hatay","Altınözü"): ["Yenişehir"],
 ("Hatay","Hassa"): ["Akbez"],
 ("Kahramanmaraş","Dulkadiroğlu"): ["İsmetpaşa","Sütçü İmam","Kanuni","Eyüp Sultan","İsa Divanlı","Yeniyurt","Elmalar","Şeyh Adil"],
 ("Kahramanmaraş","Onikişubat"): ["Hayrullah","Kurtlar","Şehit Abdullah Çavuş","Şahinkaya","Yörükselim"],
 ("Kahramanmaraş","Göksun"): ["Büyükkızılcık"],
 ("Adıyaman","Merkez"): ["Alitaşı","Yeni","Cumhuriyet","Siteler","Yeşilyurt","Karapınar","Altınşehir","Hoca Ömer","Varlık"],
 ("Malatya","Battalgazi"): ["Alacakapı","Zafer","Karabağlar"],
 ("Malatya","Yeşilyurt"): ["Bostanbaşı","Tecde","Gündüzbey"],
 ("Malatya","Akçadağ"): ["Çobanuşağı"],
 ("Gaziantep","Nurdağı"): ["Kurudere","Sayburun"],
 ("Gaziantep","İslahiye"): ["Çamlıca"],
 ("Gaziantep","Nizip"): ["Menderes"],
 ("Gaziantep","Şehitkamil"): ["Batıkent","İbrahimli"],
 ("Osmaniye","Merkez"): ["Alibeyli","Fakıuşağı"],
}
IL_MERKEZ = {"Hatay":(36.20,36.16),"Kahramanmaraş":(37.58,36.93),"Adıyaman":(37.76,38.28),"Malatya":(38.35,38.31),"Gaziantep":(37.07,37.38),"Osmaniye":(37.07,36.25),"Adana":(37.00,35.32),"Kilis":(36.72,37.12),"Diyarbakır":(37.92,40.21),"Elazığ":(38.67,39.22),"Şanlıurfa":(37.16,38.79)}
IL_TAKMA = {"Kahramanmaraş":["maraş","k.maraş","kmaraş","k. maraş"],"Gaziantep":["antep","g.antep"],"Şanlıurfa":["urfa"]}
out = {"_aciklama": "Afet bölgesi 11 il, tüm ilçeler ve seçilmiş mahalleler. Koordinatlar ilçe merkezlerinin yaklaşık değerleridir (yaklaşık 1-2 km hassasiyet).",
       "iller": []}
for il, ilceler in ILCELER.items():
    out["iller"].append({"ad": il, "takma_adlar": IL_TAKMA.get(il, []), "merkez": IL_MERKEZ[il],
        "ilceler": [{"ad": a, "merkez": [la, lo], "mahalleler": MAHALLELER.get((il, a), [])} for a, la, lo in ilceler]})
json.dump(out, open("data/gazetteer.json","w"), ensure_ascii=False, indent=1)
print(sum(len(i["ilceler"]) for i in out["iller"]), "ilçe", sum(len(v) for v in MAHALLELER.values()), "mahalle")
