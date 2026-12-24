"""Names and nicknames of the AI entrants, by language (`competition_names`).

`COUNTRY_LANGUAGES` lists official languages only. In each language, `men` and `women` are first
names, `last` family names (`last_women` where the form changes), and `nicknames` whimsical
creatures in the spirit of Magic, never an official character's, each with its English meaning
after the bar. Names in another alphabet also carry their romanized form after a bar.
"""

from __future__ import annotations

from typing import TypedDict

# ISO 3166 codes the app can draw as a small flag (`PlayerPortrait.tsx`); keep both lists in step.
COUNTRY_LANGUAGES: dict[str, tuple[str, ...]] = {
    "fr": ("fr",), "be": ("nl", "fr", "de"), "it": ("it",), "ie": ("ga", "en"), "de": ("de",),
    "nl": ("nl",), "at": ("de",), "pl": ("pl",), "ua": ("uk",), "ee": ("et",), "lt": ("lt",),
    "hu": ("hu",), "ro": ("ro",), "co": ("es",), "jp": ("ja",), "se": ("sv",), "no": ("no",),
    "fi": ("fi", "sv"), "dk": ("da",), "is": ("is",), "ch": ("de", "fr", "it", "rm"),
    "ca": ("en", "fr"),
}
COUNTRY_NAMES = {
    "fr": "France", "be": "Belgium", "it": "Italy", "ie": "Ireland", "de": "Germany",
    "nl": "Netherlands", "at": "Austria", "pl": "Poland", "ua": "Ukraine", "ee": "Estonia",
    "lt": "Lithuania", "hu": "Hungary", "ro": "Romania", "co": "Colombia", "jp": "Japan",
    "se": "Sweden", "no": "Norway", "fi": "Finland", "dk": "Denmark", "is": "Iceland",
    "ch": "Switzerland", "ca": "Canada",
}
LANGUAGE_NAMES = {
    "fr": "French", "nl": "Dutch", "de": "German", "it": "Italian", "ga": "Irish",
    "en": "English", "pl": "Polish", "uk": "Ukrainian", "et": "Estonian", "lt": "Lithuanian",
    "hu": "Hungarian", "ro": "Romanian", "es": "Spanish", "ja": "Japanese", "sv": "Swedish",
    "no": "Norwegian", "fi": "Finnish", "da": "Danish", "is": "Icelandic", "rm": "Romansh",
}
# The family name comes first.
FAMILY_FIRST = {"hu", "ja"}


class _Required(TypedDict):
    men: str
    women: str
    last: str
    nicknames: str


class LanguageNames(_Required, total=False):
    last_women: str


NAMES: dict[str, LanguageNames] = {
    "fr": {
        "men": "Gontran, Hippolyte, Anatole, Barnabé, Firmin, Prosper, Octave, Gédéon",
        "women": "Berthe, Eulalie, Léopoldine, Honorine, Hortense, Sidonie, Adélaïde, Rosalie",
        "last": "Lefèvre, Moreau, Girard, Fontaine, Chevalier, Marchand, Perrin, Dumont, Renard, Colin, Berger, Poirier",
        "nicknames": "Gobelin Comptable|Accountant Goblin, Golem de Grand-Mère|Grandma's Golem, "
        "Troll du Mardi Soir|Tuesday Night Troll, Sorcier Caféinomane|Caffeine-Addicted Wizard, "
        "Satyre Fiscaliste|Tax Expert Satyr, Kraken en Pantoufles|Kraken in Slippers, "
        "Liche à Lunettes|Lich with Glasses, Hydre Insomniaque|Sleepless Hydra, "
        "Druide Distrait|Absent-Minded Druid, Sphinx Myope|Short-Sighted Sphinx, "
        "Ondin Bibliothécaire|Librarian Merfolk, Ogre Philosophe|Philosopher Ogre, "
        "Drake en Retraite|Retired Drake, Spectre Mélomane|Music-Loving Specter",
    },
    "nl": {
        "men": "Joost, Pieter, Willem, Bram, Sander, Maarten, Daan, Thijs",
        "women": "Marijke, Saskia, Femke, Anneke, Lotte, Sanne, Griet, Mieke",
        "last": "de Vries, Jansen, van Dijk, Bakker, Visser, Smit, Mulder, Peeters, Janssens, Maes, Willems, Claes",
        "nicknames": "Slaperige Draak|Sleepy Dragon, Vrolijke Kobold|Cheerful Kobold, "
        "Hongerige Reus|Hungry Giant, Verstrooide Tovenaar|Absent-Minded Wizard, "
        "Luie Trol|Lazy Troll, Wijze Uil|Wise Owl, Zingende Dwerg|Singing Dwarf, "
        "Boze Kabouter|Angry Gnome, Fietsende Heks|Cycling Witch, Beleefde Vampier|Polite Vampire, "
        "Kleine Kraken|Little Kraken, Oude Ridder|Old Knight",
    },
    "de": {
        "men": "Klaus, Jürgen, Otto, Friedrich, Matthias, Stefan, Lukas, Wolfgang",
        "women": "Heike, Ursula, Greta, Liesl, Ingrid, Katrin, Johanna, Hannelore",
        "last": "Müller, Schneider, Fischer, Weber, Wagner, Becker, Hoffmann, Gruber, Huber, Steiner, Keller, Zimmermann",
        "nicknames": "Müder Drache|Tired Dragon, Pünktlicher Goblin|Punctual Goblin, "
        "Hungriger Oger|Hungry Ogre, Zerstreuter Zauberer|Absent-Minded Wizard, "
        "Höflicher Vampir|Polite Vampire, Schlaflose Hydra|Sleepless Hydra, "
        "Singender Zwerg|Singing Dwarf, Fauler Troll|Lazy Troll, Schlaue Eule|Clever Owl, "
        "Tanzendes Skelett|Dancing Skeleton, Kleiner Riese|Little Giant, "
        "Sparsamer Kobold|Thrifty Kobold",
    },
    "it": {
        "men": "Gaetano, Luca, Matteo, Ettore, Giacomo, Salvatore, Paolo, Umberto",
        "women": "Chiara, Francesca, Ornella, Giulia, Lucia, Rosalba, Beatrice, Caterina",
        "last": "Rossi, Bianchi, Ferrari, Romano, Colombo, Ricci, Marino, Greco, Conti, Bernasconi, Moretti, Fontana",
        "nicknames": "Drago Assonnato|Sleepy Dragon, Goblin Contabile|Accountant Goblin, "
        "Strega Distratta|Absent-Minded Witch, Nano Canterino|Singing Dwarf, "
        "Orco Gentile|Kind Ogre, Fantasma Timido|Shy Ghost, Gigante Affamato|Hungry Giant, "
        "Sfinge Curiosa|Curious Sphinx, Cavaliere Pigro|Lazy Knight, "
        "Gufo Saggio|Wise Owl, Vampiro a Dieta|Vampire on a Diet, Mago Senza Mana|Wizard Without Mana",
    },
    "ga": {
        "men": "Seán, Pádraig, Oisín, Cormac, Tadhg, Fionn, Ruairí, Diarmuid",
        "women": "Siobhán, Niamh, Aoife, Gráinne, Caoimhe, Sinéad, Róisín, Orla",
        "last": "Ó Murchú, Ó Briain, Ó Conaill, Ó Dálaigh, Ó Néill, Ó Riain",
        "last_women": "Ní Mhurchú, Ní Bhriain, Ní Chonaill, Ní Dhálaigh, Ní Néill, Ní Riain",
        "nicknames": "An Púca Codlatach|The Sleepy Pooka, An Leipreachán Santach|The Greedy Leprechaun, "
        "An Cat Fiáin|The Wild Cat, An Draoi Dearmadach|The Forgetful Druid, "
        "An Dragan Beag|The Little Dragon, An Broc Cliste|The Clever Badger, "
        "An Fathach Cúthail|The Shy Giant, An Sionnach Rua|The Red Fox, "
        "An Préachán Glórach|The Noisy Crow, An Taibhse Tuirseach|The Tired Ghost, "
        "An Ridire Fliuch|The Wet Knight, An Gabhar Crosta|The Cross Goat",
    },
    "en": {
        "men": "Angus, Gordon, Desmond, Declan, Wallace, Trevor, Nigel, Stuart",
        "women": "Mabel, Winnifred, Heather, Fiona, Maureen, Edith, Shannon, Beryl",
        "last": "Campbell, Murphy, Fraser, MacDonald, Tremont, Walsh, Kelly, Graham, Sinclair, Byrne, Doyle, Whitfield",
        "nicknames": "Accountant Goblin|Accountant Goblin, Sleepless Hydra|Sleepless Hydra, "
        "Polite Ogre|Polite Ogre, Kraken in Slippers|Kraken in Slippers, "
        "Grandma's Golem|Grandma's Golem, Tuesday Night Troll|Tuesday Night Troll, "
        "Short-Sighted Sphinx|Short-Sighted Sphinx, Retired Drake|Retired Drake, "
        "Forgetful Druid|Forgetful Druid, Thrifty Kobold|Thrifty Kobold, "
        "Hockey-Mad Wurm|Hockey-Mad Wurm, Soggy Knight|Soggy Knight",
    },
    "pl": {
        "men": "Zbigniew, Tomasz, Kazimierz, Wojciech, Andrzej, Marek, Bartosz, Stanisław",
        "women": "Agnieszka, Małgorzata, Katarzyna, Jadwiga, Halina, Zofia, Bożena, Dorota",
        "last": "Nowak, Wójcik, Kowalczyk, Mazur, Krawczyk, Zając, Wieczorek, Dudek, Wróbel, Pawlak, Sikora, Walczak",
        "nicknames": "Śpiący Smok|Sleeping Dragon, Wesoły Goblin|Cheerful Goblin, "
        "Głodny Wilk|Hungry Wolf, Leniwy Troll|Lazy Troll, Mądra Sowa|Wise Owl, "
        "Zły Krasnolud|Angry Dwarf, Chytry Lis|Cunning Fox, "
        "Roztargniony Czarodziej|Absent-Minded Wizard, Mały Olbrzym|Little Giant, "
        "Cichy Duch|Quiet Ghost, Uprzejmy Wampir|Polite Vampire, Stary Niedźwiedź|Old Bear",
    },
    "uk": {
        "men": "Тарас|Taras, Богдан|Bohdan, Остап|Ostap, Микола|Mykola, Андрій|Andrii, Василь|Vasyl, Назар|Nazar, Юрій|Yurii",
        "women": "Оксана|Oksana, Леся|Lesia, Соломія|Solomiia, Ганна|Hanna, Марічка|Marichka, Дарина|Daryna, Наталія|Nataliia, Богдана|Bohdana",
        "last": "Шевчук|Shevchuk, Коваленко|Kovalenko, Бондаренко|Bondarenko, Ткаченко|Tkachenko, Кравченко|Kravchenko, Мельник|Melnyk, Савченко|Savchenko, Марченко|Marchenko, Гончар|Honchar, Лисенко|Lysenko",
        "nicknames": "Сонний Дракон|Sleepy Dragon, Веселий Гоблін|Cheerful Goblin, "
        "Голодний Вовк|Hungry Wolf, Лінивий Троль|Lazy Troll, Мудра Сова|Wise Owl, "
        "Сердитий Гном|Angry Dwarf, Хитрий Лис|Cunning Fox, Забудькуватий Чаклун|Forgetful Wizard, "
        "Малий Велетень|Little Giant, Тихий Привид|Quiet Ghost, Ввічливий Вампір|Polite Vampire, "
        "Старий Ведмідь|Old Bear",
    },
    "et": {
        "men": "Jaan, Toomas, Margus, Kalev, Priit, Rein, Tõnu, Urmas",
        "women": "Kersti, Liis, Maarika, Tiina, Piret, Leelo, Aino, Külli",
        "last": "Tamm, Saar, Sepp, Mägi, Kask, Kukk, Rebane, Ilves, Pärn, Koppel, Luik, Oja",
        "nicknames": "Unine Lohe|Sleepy Dragon, Rõõmus Goblin|Cheerful Goblin, "
        "Näljane Hunt|Hungry Wolf, Laisk Troll|Lazy Troll, Tark Öökull|Wise Owl, "
        "Vihane Päkapikk|Angry Dwarf, Kaval Rebane|Cunning Fox, Hajameelne Võlur|Absent-Minded Wizard, "
        "Väike Hiiglane|Little Giant, Vaikne Kummitus|Quiet Ghost, "
        "Viisakas Vampiir|Polite Vampire, Vana Karu|Old Bear",
    },
    "lt": {
        "men": "Jonas, Vytautas, Mindaugas, Darius, Kęstutis, Tomas, Algirdas, Rimas",
        "women": "Rūta, Eglė, Jūratė, Daiva, Aušra, Giedrė, Birutė, Milda",
        "last": "Kazlauskas, Petrauskas, Jankauskas, Stankevičius, Butkus, Žukauskas",
        "last_women": "Kazlauskienė, Petrauskienė, Jankauskienė, Stankevičienė, Butkienė, Žukauskienė",
        "nicknames": "Mieguistas Drakonas|Sleepy Dragon, Linksmas Goblinas|Cheerful Goblin, "
        "Alkanas Vilkas|Hungry Wolf, Tingus Trolis|Lazy Troll, Išmintinga Pelėda|Wise Owl, "
        "Piktas Nykštukas|Angry Dwarf, Gudri Lapė|Cunning Fox, "
        "Užmaršus Burtininkas|Forgetful Wizard, Mažas Milžinas|Little Giant, "
        "Tylus Vaiduoklis|Quiet Ghost, Drąsus Ežys|Brave Hedgehog, Senas Lokys|Old Bear",
    },
    "hu": {
        "men": "Zoltán, László, Gábor, Attila, Bence, Ferenc, Miklós, Tibor",
        "women": "Ágnes, Ildikó, Zsófia, Katalin, Erzsébet, Réka, Piroska, Judit",
        "last": "Nagy, Kovács, Tóth, Szabó, Horváth, Varga, Kiss, Molnár, Farkas, Balogh, Juhász, Lakatos",
        "nicknames": "Álmos Sárkány|Sleepy Dragon, Vidám Goblin|Cheerful Goblin, "
        "Éhes Farkas|Hungry Wolf, Lusta Troll|Lazy Troll, Bölcs Bagoly|Wise Owl, "
        "Dühös Törpe|Angry Dwarf, Ravasz Róka|Cunning Fox, Szórakozott Varázsló|Absent-Minded Wizard, "
        "Kis Óriás|Little Giant, Csendes Kísértet|Quiet Ghost, "
        "Udvarias Vámpír|Polite Vampire, Öreg Medve|Old Bear",
    },
    "ro": {
        "men": "Vasile, Mircea, Gheorghe, Radu, Ștefan, Ilie, Dragoș, Cătălin",
        "women": "Ileana, Ioana, Mihaela, Rodica, Doina, Luminița, Sorina, Viorica",
        "last": "Popescu, Ionescu, Dumitrescu, Stan, Munteanu, Moldovan, Rusu, Ciobanu, Marin, Lupu, Croitoru, Ursu",
        "nicknames": "Dragon Somnoros|Sleepy Dragon, Goblin Vesel|Cheerful Goblin, "
        "Lup Flămând|Hungry Wolf, Trol Leneș|Lazy Troll, Bufniță Înțeleaptă|Wise Owl, "
        "Pitic Supărat|Angry Dwarf, Vulpe Vicleană|Cunning Fox, Vrăjitor Uituc|Forgetful Wizard, "
        "Uriaș Mic|Little Giant, Fantomă Tăcută|Quiet Ghost, Vampir Politicos|Polite Vampire, "
        "Urs Bătrân|Old Bear",
    },
    "es": {
        "men": "Alejandro, Hernán, Camilo, Julián, Ramiro, Fabián, Gonzalo, Ernesto",
        "women": "Valentina, Marisol, Ximena, Catalina, Rosario, Paola, Esperanza, Lucía",
        "last": "Rodríguez, Gómez, Martínez, Ramírez, Vargas, Moreno, Rojas, Castillo, Ospina, Restrepo, Cárdenas, Mejía",
        "nicknames": "Dragón Dormilón|Sleepyhead Dragon, Duende Contador|Accountant Goblin, "
        "Lobo Hambriento|Hungry Wolf, Trol Perezoso|Lazy Troll, Búho Sabio|Wise Owl, "
        "Enano Cantante|Singing Dwarf, Bruja Despistada|Absent-Minded Witch, "
        "Gigante Tímido|Shy Giant, Fantasma Bailarín|Dancing Ghost, "
        "Vampiro Educado|Polite Vampire, Mago Sin Maná|Wizard Without Mana, "
        "Esqueleto Cafetero|Coffee-Loving Skeleton",
    },
    "ja": {
        "men": "健二|Kenji, 太郎|Tarō, 浩|Hiroshi, 大輔|Daisuke, 誠|Makoto, 翔太|Shōta, 隆|Takashi, 直樹|Naoki",
        "women": "花子|Hanako, 由美|Yumi, さくら|Sakura, 恵子|Keiko, 美穂|Miho, 陽子|Yōko, 明美|Akemi, 千夏|Chinatsu",
        "last": "佐藤|Satō, 鈴木|Suzuki, 高橋|Takahashi, 田中|Tanaka, 伊藤|Itō, 渡辺|Watanabe, 山本|Yamamoto, 中村|Nakamura, 小林|Kobayashi, 加藤|Katō",
        "nicknames": "眠いドラゴン|Sleepy Dragon, 陽気なゴブリン|Cheerful Goblin, "
        "腹ペコ狼|Hungry Wolf, 怠け者のトロール|Lazy Troll, 賢いフクロウ|Wise Owl, "
        "歌うドワーフ|Singing Dwarf, ずるい狐|Cunning Fox, 忘れっぽい魔法使い|Forgetful Wizard, "
        "小さな巨人|Little Giant, 静かな幽霊|Quiet Ghost, 礼儀正しい吸血鬼|Polite Vampire, "
        "踊る骸骨|Dancing Skeleton",
    },
    "sv": {
        "men": "Björn, Lars, Göran, Sven, Anders, Håkan, Nils, Torsten",
        "women": "Astrid, Ingrid, Linnéa, Karin, Gunilla, Ulla, Maj, Elsa",
        "last": "Andersson, Johansson, Karlsson, Nilsson, Lindberg, Lindström, Bergman, Holm, Sandberg, Nyström, Forsberg, Ekström",
        "nicknames": "Sömnig Drake|Sleepy Dragon, Glad Svartalf|Cheerful Dark Elf, "
        "Hungrig Varg|Hungry Wolf, Lat Troll|Lazy Troll, Klok Uggla|Wise Owl, "
        "Arg Dvärg|Angry Dwarf, Slug Räv|Cunning Fox, Glömsk Trollkarl|Forgetful Wizard, "
        "Liten Jätte|Little Giant, Tyst Spöke|Quiet Ghost, Artig Vampyr|Polite Vampire, "
        "Gammal Björn|Old Bear",
    },
    "no": {
        "men": "Odd, Leif, Sigurd, Trond, Arne, Knut, Terje, Eivind",
        "women": "Solveig, Ragnhild, Turid, Marit, Gunhild, Randi, Bjørg, Synnøve",
        "last": "Hansen, Olsen, Larsen, Berg, Haugen, Hagen, Dahl, Lund, Solberg, Moen, Strand, Bakken",
        "nicknames": "Søvnig Drage|Sleepy Dragon, Blid Nisse|Cheerful Gnome, "
        "Sulten Ulv|Hungry Wolf, Lat Troll|Lazy Troll, Klok Ugle|Wise Owl, "
        "Sint Dverg|Angry Dwarf, Slu Rev|Cunning Fox, Glemsk Trollmann|Forgetful Wizard, "
        "Liten Kjempe|Little Giant, Stille Spøkelse|Quiet Ghost, Høflig Vampyr|Polite Vampire, "
        "Gammel Bjørn|Old Bear",
    },
    "fi": {
        "men": "Pekka, Jukka, Veikko, Antti, Timo, Eero, Väinö, Seppo",
        "women": "Aino, Kaisa, Marjatta, Sari, Päivi, Helmi, Tuulikki, Ritva",
        "last": "Korhonen, Virtanen, Mäkinen, Nieminen, Heikkinen, Koskinen, Järvinen, Lehtonen, Laine, Salonen, Karhu, Hämäläinen",
        "nicknames": "Uninen Lohikäärme|Sleepy Dragon, Iloinen Hiisi|Cheerful Goblin, "
        "Nälkäinen Susi|Hungry Wolf, Laiska Peikko|Lazy Troll, Viisas Pöllö|Wise Owl, "
        "Vihainen Kääpiö|Angry Dwarf, Ovela Kettu|Cunning Fox, Hajamielinen Velho|Absent-Minded Wizard, "
        "Pieni Jättiläinen|Little Giant, Hiljainen Haamu|Quiet Ghost, "
        "Kohtelias Vampyyri|Polite Vampire, Vanha Karhu|Old Bear",
    },
    "da": {
        "men": "Jens, Søren, Mogens, Rasmus, Henning, Niels, Torben, Asger",
        "women": "Kirsten, Bodil, Inge, Mette, Birgit, Karen, Dorthe, Signe",
        "last": "Nielsen, Jensen, Hansen, Pedersen, Andersen, Christensen, Møller, Kjær, Holm, Skov, Bruun, Lund",
        "nicknames": "Søvnig Drage|Sleepy Dragon, Glad Nisse|Cheerful Gnome, "
        "Sulten Ulv|Hungry Wolf, Doven Trold|Lazy Troll, Klog Ugle|Wise Owl, "
        "Vred Dværg|Angry Dwarf, Snu Ræv|Cunning Fox, Glemsom Troldmand|Forgetful Wizard, "
        "Lille Kæmpe|Little Giant, Stille Spøgelse|Quiet Ghost, Høflig Vampyr|Polite Vampire, "
        "Gammel Bjørn|Old Bear",
    },
    "is": {
        "men": "Jón, Sigurður, Gunnar, Ólafur, Magnús, Einar, Þorsteinn, Helgi",
        "women": "Guðrún, Sigríður, Kristín, Björk, Helga, Þórdís, Ragnheiður, Ásta",
        "last": "Jónsson, Gunnarsson, Einarsson, Magnússon, Sigurðsson, Ólafsson",
        "last_women": "Jónsdóttir, Gunnarsdóttir, Einarsdóttir, Magnúsdóttir, Sigurðardóttir, Ólafsdóttir",
        "nicknames": "Syfjaður Dreki|Sleepy Dragon, Svangur Úlfur|Hungry Wolf, "
        "Latur Tröllkarl|Lazy Troll, Vitur Ugla|Wise Owl, Reiður Dvergur|Angry Dwarf, "
        "Slægur Refur|Cunning Fox, Gleyminn Galdramaður|Forgetful Wizard, "
        "Lítill Risi|Little Giant, Þögull Draugur|Quiet Ghost, Kurteis Vampíra|Polite Vampire, "
        "Gamall Björn|Old Bear, Forvitinn Lundi|Curious Puffin",
    },
    "rm": {
        "men": "Gian, Flurin, Reto, Duri, Curdin, Andri, Giachen, Linard",
        "women": "Ladina, Seraina, Madlaina, Ursina, Flurina, Braida, Mengia, Anna",
        "last": "Caduff, Cavegn, Capaul, Decurtins, Camenisch, Tuor, Derungs, Casutt, Bezzola, Vital",
        "nicknames": "Il Dragun Stanchel|The Tired Dragon, La Stria Curiusa|The Curious Witch, "
        "Il Luf Solitari|The Lonely Wolf, L'Urs Vegl|The Old Bear, "
        "Il Gigant Pitschen|The Little Giant, Il Chamutsch Svelt|The Swift Chamois, "
        "Il Giat Nair|The Black Cat, La Vulp Cotschna|The Red Fox, "
        "Il Capricorn Superbi|The Proud Ibex, La Muntanella Pitschna|The Little Marmot",
    },
}
