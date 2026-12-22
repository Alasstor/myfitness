"""Estimador de comidas: lee «2 huevos fritos y 50 g de pan» y calcula las calorías.

Funciona dentro de la aplicación, sin internet y sin claves. Busca cada alimento en la tabla
de abajo (valores medios por 100 g ya listo para comer) y multiplica por la cantidad escrita
o, si no hay, por una ración normal. Es una estimación: por eso da también un margen.

Tabla: nombre | kcal/100 g | proteína/100 g | gramos por unidad o ración | tipo | otros nombres
  tipo u = se cuenta por unidades, r = por raciones, a = suele llevar aceite aparte
"""
import difflib
import functools
import math
import re
import unicodedata

TABLA = """
# --- huevos y lácteos
Huevo|143|12.6|55|ua|huevo cocido;huevo duro;huevo escalfado;huevo a la plancha
Huevo frito|196|13.6|50|u|
Clara de huevo|52|11|33|u|clara
Huevos revueltos|165|11|120|r|revuelto;revuelto de huevo
Tortilla francesa|170|12|120|u|tortilla a la francesa;tortilla de atun
Tortilla de patata|190|6.5|150|r|tortilla de patatas;tortilla española;pincho de tortilla;tortilla;pincho tortilla
Leche entera|63|3.2|250|r|
Leche semidesnatada|46|3.4|250|r|leche;leche semi
Leche desnatada|35|3.5|250|r|
Bebida de avena|45|0.8|250|r|leche de avena
Bebida de soja|40|3.3|250|r|leche de soja
Bebida de almendra|24|0.5|250|r|leche de almendra;leche de almendras
Yogur natural|61|3.8|125|u|yogur;yogurt;yogur entero
Yogur desnatado|42|4.3|125|u|yogur 0%;yogur 0
Yogur griego|115|5.5|125|u|yogur griego natural
Yogur proteico|62|10|150|u|yogur de proteinas;yogur proteinas;yogur alto en proteinas;skyr
Yogur de sabores|85|3.5|125|u|yogur azucarado;yogur de fresa;yogur de limon
Kéfir|60|3.4|200|r|
Queso fresco batido|46|8|200|r|queso batido;queso batido 0%
Queso fresco|174|12|60|r|queso de burgos;burgos;requeson
Queso curado|400|27|30|r|queso manchego;queso;queso semicurado;queso de oveja
Queso cabrales|385|21|30|r|cabrales;queso azul;roquefort;gamoneu
Queso en lonchas|330|24|20|u|queso havarti;queso gouda;queso edam;loncha de queso;queso emmental
Queso de cabra|300|19|40|r|rulo de cabra
Queso crema|250|6|25|r|queso philadelphia;philadelphia;queso de untar
Mozzarella|255|18|60|r|burrata
Queso rallado|390|29|15|r|parmesano
Mantequilla|740|0.7|10|r|
Margarina|600|0.2|10|r|
Nata|320|2.2|30|r|nata para cocinar;crema de leche
Natillas|120|3.5|125|u|
Flan|140|4.5|110|u|flan de huevo
Arroz con leche|150|3.8|170|r|
Cuajada|90|5|135|u|
# --- pan, cereales y desayuno
Pan|265|8.5|50|r|pan blanco;barra de pan;pan de barra;baguette;panecillo;bollo de pan
Pan integral|245|9.5|50|r|pan de centeno;pan de semillas
Pan de molde|260|8.5|28|u|pan bimbo;pan de molde integral;rebanada de pan de molde
Tostada|270|9|50|ua|pan tostado;tostada de pan;tostada integral;pan con tomate;tostada con tomate;tosta
Biscote|390|11|9|u|biscottes;pan tostado wasa
Tortita de arroz|385|8|8|u|tortita de maiz;tortas de arroz;tortitas de arroz
Picos|410|11|20|r|colines;regañas;picatostes
Pan de pita|270|9|65|u|pita
Tortilla de trigo|305|8|60|u|wrap;tortilla de maiz;fajita sin relleno
Avena|375|13|50|r|copos de avena;porridge;gachas
Muesli|380|10|50|r|granola
Cereales|380|7.5|40|r|cereales de desayuno;corn flakes;copos de maiz
Cereales de chocolate|385|6.5|40|r|
Galleta maría|440|7|6|u|galleta;maria;galletas maria;galleta tostada
Galleta digestive|480|7|15|u|digestive;galleta integral
Galleta de chocolate|495|6|13|u|galleta con chocolate;oreo;cookie;principe
Cruasán|410|7.5|60|u|croissant;croisant;curasan
Cruasán de chocolate|430|7|75|u|napolitana;napolitana de chocolate;caracola
Magdalena|400|6|35|u|sobao;muffin pequeño
Muffin|400|6|100|u|
Bizcocho|370|6|70|r|bizcocho casero;trozo de bizcocho
Churro|390|5|30|u|porra
Chocolate a la taza|130|3.5|200|r|chocolate caliente
Donut|420|6|55|u|berlina;rosquilla
Ensaimada|440|7|60|u|
Tortitas|230|6|60|u|tortitas americanas;crepe;frixuelo;frisuelo;filloa
Mermelada|240|0.4|20|r|confitura
Miel|310|0.4|15|r|
Azúcar|400|0|7|r|sobre de azucar;azucarillo
Crema de cacahuete|600|25|20|r|mantequilla de cacahuete
Nocilla|540|6|20|r|nutella;crema de cacao
Cacao soluble|380|6|15|r|cola cao;colacao;nesquik
Leche con cacao|75|3.4|250|r|leche con cola cao;leche con colacao;vaso de cola cao;batido de chocolate
# --- bebidas
Café solo|2|0.2|50|r|cafe;cafe americano;espresso;americano
Café con leche|38|2.4|180|r|cafe latte;cappuccino;capuchino;cafe con leche semidesnatada
Cortado|25|1.6|80|r|cafe cortado
Infusión|1|0|200|r|te;te verde;manzanilla;poleo;menta poleo;infusion
Agua|0|0|250|r|agua con gas
Zumo de naranja|45|0.7|200|r|zumo;zumo natural;zumo de fruta;zumo de piña
Refresco|42|0|330|u|coca cola;cocacola;fanta;refresco de cola;kas;sprite;nestea;aquarius;tonica
Refresco zero|1|0|330|u|coca cola zero;cocacola zero;refresco sin azucar;coca cola sin azucar;coca cola light;coca zero;fanta zero;tonica zero
Bebida isotónica|25|0|500|r|isotonico;isotonica;gatorade;powerade
Cerveza|43|0.4|330|u|tercio;lata de cerveza;botellin;estrella;mahou;jarra de cerveza
Caña|43|0.4|200|u|caña de cerveza;cañita;zurito
Cerveza sin alcohol|22|0.3|330|u|cerveza sin;cerveza 0,0;cerveza 0;caña sin;sin alcohol
Radler|38|0.2|330|u|clara de limon;cerveza con limon;clara con limon
Sidra|42|0|700|u|botella de sidra;sidrina
Culín de sidra|42|0|100|u|culin;culin;vaso de sidra;culete
Vino|80|0.1|130|u|copa de vino;vino tinto;vino blanco;tinto;rioja;ribera;albariño;blanco
Tinto de verano|50|0|300|u|sangria;calimocho;kalimotxo
Cava|75|0.2|120|u|champan;copa de cava
Vermut|140|0|100|u|vermouth
Cubata|80|0|300|u|gin tonic;gintonic;ron cola;ron con cola;whisky con cola;copa;combinado;ron cocacola;cubalibre
Chupito|230|0|40|u|orujo;licor;whisky;ron;licor de hierbas;crema de orujo
Batido de proteínas|110|22|300|x|proteina;batido de proteina;batido proteico;whey;scoop;cazo de proteina
Barrita de proteínas|360|33|55|u|barrita proteica;barrita de proteina
Barrita energética|400|6|40|u|barrita;barrita de cereales
Gel energético|260|0|40|u|gel
# --- fruta
Plátano|89|1.1|120|u|banana
Manzana|52|0.3|170|u|
Naranja|47|0.9|170|u|
Mandarina|50|0.8|80|u|clementina
Pera|57|0.4|160|u|
Kiwi|61|1.1|75|u|
Uvas|69|0.7|150|r|racimo de uvas;uva
Fresas|33|0.7|150|r|
Melocotón|40|0.9|170|u|nectarina;paraguayo;paraguaya
Albaricoque|48|1.4|45|u|
Ciruela|46|0.7|60|u|
Cerezas|63|1.1|120|r|cereza
Sandía|30|0.6|250|r|
Melón|34|0.8|250|r|
Piña|50|0.5|150|r|
Piña en almíbar|75|0.4|100|r|
Mango|60|0.8|200|u|
Arándanos|57|0.7|80|r|frambuesa;frambuesas;moras;frutos rojos
Granada|83|1.7|120|r|
Higo|74|0.8|50|u|breva
Fruta|55|0.7|160|u|pieza de fruta;macedonia
Aguacate|160|2|140|u|guacamole
Dátil|280|2.5|15|u|
Pasas|300|3|30|r|orejones;fruta deshidratada
# --- frutos secos y picoteo
Nueces|655|15|25|r|nuez
Almendras|600|21|25|r|
Avellanas|630|15|25|r|
Cacahuetes|600|26|30|r|cacahuete;cacahues
Anacardos|560|18|25|r|
Pistachos|570|20|25|r|
Frutos secos|600|19|30|r|frutos secos variados;coctel de frutos secos
Pipas|590|22|30|r|pipas de girasol
Aceitunas|150|1|40|r|oliva;olivas
Patatas fritas de bolsa|535|6|45|r|patatas de bolsa;bolsa de patatas;chips;patatas chips
Doritos|500|7|45|r|nachos;triangulos de maiz
Gusanitos|500|6|30|r|cheetos;ganchitos;risketos
Palomitas|480|9|40|r|palomitas de maiz
Altramuces|120|15|50|r|
Hummus|250|7.5|60|r|
Encurtidos|25|1|50|r|pepinillo;pepinillos;banderilla;gilda
# --- carne
Pechuga de pollo|165|30|150|ra|pollo;pollo a la plancha;filete de pollo;pechuga;pollo plancha;pollo a la parrilla
Pechuga de pavo|140|29|150|ra|pavo;pavo a la plancha;filete de pavo
Pollo asado|215|26|200|r|muslo de pollo;cuarto de pollo;pollo al horno;pitu de caleya;pitu caleya;contramuslo
Alitas de pollo|260|23|40|u|alita;alita de pollo;alitas
Pollo empanado|270|19|150|r|pechuga empanada;filete empanado;escalope;milanesa;san jacobo
Nuggets de pollo|280|15|18|u|nugget;nuggets;fingers de pollo;finger de pollo
Ternera a la plancha|200|28|160|ra|filete de ternera;ternera;filete;bistec
Entrecot|250|25|250|r|entrecote;chuleton;chuletón;lomo alto;lomo bajo
Solomillo de ternera|190|28|180|ra|solomillo
Carne guisada|155|16|250|r|estofado;ternera guisada;carne gobernada;estofado de ternera;ragut;guiso de carne;carrilleras;carrillera
Carne picada|230|20|120|r|albondiga sin salsa
Albóndigas|190|13|35|u|albondiga;albondigas en salsa
Hamburguesa sola|230|22|120|u|hamburguesa de ternera sin pan;hamburguesa sin pan
Lomo de cerdo|190|27|130|ra|lomo;cinta de lomo;filete de cerdo;lomo a la plancha
Chuleta de cerdo|240|25|150|r|chuleta;chuletas
Costillas|300|22|250|r|costilla;costillas de cerdo;costillar
Secreto ibérico|320|18|180|r|pluma iberica;presa iberica;secreto
Solomillo de cerdo|150|27|160|ra|solomillo iberico
Cordero asado|260|24|220|r|cordero;chuletillas de cordero;lechazo;cordero a la estaca;cabrito
Panceta|400|15|60|r|bacon;beicon;tocino;lacon frito
Lacón|150|24|100|r|codillo
Conejo|175|28|200|r|conejo guisado
Parrillada de carne|270|22|350|r|parrillada;barbacoa
Hígado|160|24|130|r|higado encebollado
# --- embutido
Jamón serrano|240|31|40|r|jamon;jamon iberico;jamon curado
Jamón cocido|105|19|40|r|jamon york;jamon de york;york
Fiambre de pavo|95|17|40|r|pechuga de pavo en lonchas;pavo en lonchas;fiambre
Chorizo|400|22|40|r|chorizo iberico;chorizo asturiano
Chorizo a la sidra|330|16|120|r|chorizos a la sidra
Salchichón|420|24|40|r|fuet;salami;longaniza
Lomo embuchado|215|42|30|r|caña de lomo;cecina
Mortadela|290|14|40|r|chopped
Salchicha|270|12|45|u|salchicha de frankfurt;frankfurt
Salchicha fresca|290|14|70|u|criollo;butifarra
Morcilla|330|13|60|r|
Paté|320|12|25|r|foie;sobrasada
# --- pescado y marisco
Merluza|85|17|180|ra|pescadilla;merluza a la plancha;pescado blanco;pescado;pescado a la plancha;gallo;lenguado
Merluza a la romana|180|14|180|r|pescado rebozado;pescado frito;merluza rebozada;fritos de merluza
Merluza a la sidra|120|14|250|r|merluza en salsa
Bacalao|100|22|180|ra|bacalao a la plancha
Bacalao al pil pil|230|16|200|r|bacalao a la vizcaina
Salmón|205|21|150|ra|salmon a la plancha;salmon al horno
Salmón ahumado|180|22|50|r|
Atún fresco|145|24|150|ra|bonito;atun a la plancha;bonito a la plancha;ventresca
Bonito con tomate|150|16|220|r|atun con tomate;rollo de bonito
Atún en lata al natural|105|24|56|u|atun al natural;lata de atun al natural;lata atun natural
Atún en lata en aceite|190|25|56|u|atun;lata de atun;atun de lata;atun en aceite;bonito en aceite
Sardinas|200|22|120|r|sardina;sardinas a la plancha;parrocha;parrochas
Sardinas en lata|210|24|85|u|lata de sardinas;caballa en lata;mejillones en escabeche
Boquerones|150|19|80|r|boquerones en vinagre;anchoas;anchoa
Boquerones fritos|260|19|130|r|bocartes fritos;bocartes;pescadito frito
Dorada|110|20|200|ra|lubina;dorada al horno;lubina al horno;besugo;rodaballo;rape;pixin
Pixín frito|210|17|180|r|rape frito;pixin rebozado
Trucha|140|20|180|ra|
Gambas|95|20|120|r|langostino;langostinos;gambas a la plancha;gamba
Gambas al ajillo|190|15|150|r|
Mejillones|90|13|120|r|mejillones al vapor;almejas;berberechos
Fabes con almejas|130|8|350|r|fabes con marisco
Calamares a la romana|230|14|150|r|calamares;calamares fritos;rabas;chopitos;calamar
Pulpo a la gallega|160|18|150|r|pulpo;pulpo a feira
Sepia a la plancha|90|17|180|ra|sepia;chipiron;chipirones;calamar a la plancha
Marisco|95|19|200|r|mariscada;centollo;nécora;andarica;percebes;bogavante;oricios
Palitos de cangrejo|95|8|16|u|surimi;palito de cangrejo
Sushi|155|6|28|u|nigiri;maki;pieza de sushi;uramaki
# --- cuchara
Lentejas|125|7.5|350|r|lentejas con chorizo;lentejas estofadas;plato de lentejas
Lentejas con verduras|95|6.5|350|r|lentejas con verdura;lentejas viudas
Garbanzos guisados|135|7.5|350|r|garbanzos;garbanzos con espinacas;potaje;potaje de garbanzos
Garbanzos cocidos|130|7.5|150|r|garbanzos de bote
Cocido|150|9|450|r|cocido madrileño;cocido completo
Fabada|175|9|400|r|fabada asturiana;fabes;fabes con compango
Pote asturiano|125|6.5|400|r|pote;pote de berzas
Alubias|125|7|350|r|judias blancas;alubias blancas;alubias guisadas;judiones
Alubias cocidas|105|7|150|r|alubias de bote
Callos|150|13|300|r|callos a la asturiana;callos con garbanzos
Marmitako|110|8|350|r|caldereta;caldereta de pescado;patatas con bonito
Patatas guisadas|105|3.5|350|r|patatas con carne;patatas con costilla;patatas a la riojana;patatas a la importancia
Sopa|40|2|300|r|sopa de fideos;sopa de pollo;caldo;consome;sopa de pescado;sopa de marisco
Sopa de ajo|80|3|300|r|
Puré de verduras|50|1.5|300|r|crema de verduras;crema de calabacin;crema de calabaza;pure de calabacin;pure;crema;pure de calabaza
Gazpacho|45|0.8|250|r|
Salmorejo|100|2|250|r|
# --- arroz, pasta y patata
Arroz blanco|130|2.7|180|ra|arroz;arroz cocido;arroz hervido;arroz basmati
Arroz integral|125|2.7|180|ra|
Arroz a la cubana|165|5|350|r|arroz con huevo;arroz con tomate y huevo
Paella|155|7|350|r|arroz con marisco;arroz con pollo;arroz con bogavante;arroz caldoso;arroz negro;arroz con pitu;fideua
Risotto|165|4.5|300|r|
Arroz tres delicias|170|5|250|r|arroz frito
Pasta cocida|150|5.3|200|ra|pasta;macarrones;espaguetis;espagueti;tallarines;fideos;pasta integral;pasta hervida
Pasta en crudo|355|12.5|80|ra|pasta seca;pasta cruda
Arroz en crudo|355|7|70|ra|arroz crudo;arroz seco
Pasta con tomate|140|4.8|300|r|macarrones con tomate;espaguetis con tomate
Pasta boloñesa|160|8|350|r|espaguetis a la boloñesa;macarrones con carne;macarrones con chorizo;pasta con carne;macarrones boloñesa
Pasta carbonara|220|8.5|300|r|espaguetis carbonara;espaguetis a la carbonara
Pasta al pesto|210|6.5|280|r|
Lasaña|145|8|350|r|canelones;lasaña de carne;canelon
Ñoquis|160|4.5|220|r|gnocchi
Raviolis|190|8|220|r|tortellini;ravioli
Ensalada de pasta|160|5|300|r|ensalada de arroz
Cuscús|115|3.8|180|ra|quinoa;bulgur
Patata cocida|80|1.9|200|ra|patata;patatas cocidas;patata hervida;cachelos;patata al vapor
Patata asada|100|2.4|200|r|patatas asadas;patatas al horno;patatas panaderas;patata al microondas
Patatas fritas|300|3.6|150|r|patata frita;patatas fritas caseras
Patatas bravas|210|3|200|r|bravas;patatas alioli;patatas ali oli;patatas al cabrales
Puré de patata|100|2|200|r|pure de patatas
Boniato|90|1.7|200|r|batata;boniato asado
Ensaladilla rusa|190|4|200|r|ensaladilla
# --- verdura
Ensalada mixta|45|2|250|ra|ensalada;ensalada verde
Ensalada completa|105|6|350|r|ensalada con atun;ensalada mixta con atun;ensalada cesar;ensalada de queso de cabra
Lechuga|15|1.3|80|ra|canonigos;rucula;brotes;espinacas crudas
Tomate|20|0.9|130|ua|tomates cherry;tomate cherry
Pepino|14|0.7|120|ra|
Zanahoria|40|0.9|80|u|
Cebolla|40|1.1|80|r|
Pimiento|28|1|120|ra|pimientos asados;pimientos del piquillo;pimiento rojo;pimiento verde
Pimientos de padrón|110|2|100|r|padron;padrones;pimientos padron
Brócoli|34|2.8|200|ra|coliflor;brecol
Judías verdes|32|1.9|200|ra|judia verde;vainas
Judías verdes con patata|65|2|300|ra|verdura con patata
Verduras|40|2|200|ra|verdura;verduras a la plancha;verdura cocida;verduras salteadas;menestra;parrillada de verduras;salteado de verduras;verduras al horno
Espinacas|25|2.9|180|ra|acelgas;berza;repollo;col
Calabacín|18|1.2|200|ra|berenjena;calabaza
Berenjena rellena|120|7|300|r|calabacin relleno;pimientos rellenos
Alcachofas|47|3|150|ra|alcachofa
Espárragos|20|2|100|ra|esparragos;esparrago;esparragos trigueros
Champiñones|30|3|150|ra|setas;champiñon
Guisantes|80|5.4|120|ra|guisantes con jamon;habas
Maíz|95|3|80|r|maiz dulce;mazorca
Pisto|75|1.5|250|r|
Escalivada|65|1.3|200|r|
Tofu|130|14|125|ra|
Heura|140|19|120|ra|seitan;soja texturizada
# --- platos, bocadillos y comida rápida
Cachopo|250|16|500|u|cachopo de ternera
Medio cachopo|250|16|250|u|
Croquetas|230|8|35|u|croqueta;croqueta de jamon
Empanada|280|9|130|r|empanada gallega;empanada de atun;trozo de empanada
Empanadilla|300|9|45|u|empanadillas
Tortos con picadillo|300|11|180|r|tortos;torto;picadillo;torto con picadillo;tortos con huevo
Huevos rotos|190|8|350|r|huevos rotos con jamon;huevos con patatas;huevos estrellados
Huevos con jamón y patatas|200|11|400|r|plato combinado;huevos fritos con patatas
Bocadillo de jamón|255|14|180|u|bocadillo de jamon serrano;bocata de jamon;bocadillo;bocata
Bocadillo de tortilla|225|8|230|u|bocata de tortilla;bocadillo de tortilla de patata
Bocadillo de lomo|260|16|230|u|bocadillo de lomo con queso;bocata de lomo;bocadillo de calamares;pepito de ternera;pepito
Bocadillo de chorizo|330|14|160|u|bocadillo de embutido;bocata de chorizo;bocadillo de queso;bollo preñao;bollo preñado
Bocadillo de atún|240|13|200|u|bocata de atun;bocadillo vegetal;bocadillo de pavo
Sándwich mixto|260|14|140|u|sandwich mixto;bikini;sandwich de jamon y queso
Sándwich vegetal|215|7|190|u|sandwich vegetal;sandwich;sandwich club
Hamburguesa completa|250|13|270|u|hamburguesa;hamburguesa con queso;burger;hamburguesa con pan;big mac;whopper
Menú de hamburguesa|225|8|480|u|menu de hamburguesa;menu burger;menu mcdonalds;menu burger king;menu big mac
Perrito caliente|260|10|150|u|perrito;hot dog
Kebab|215|12|350|u|durum;doner;kebap;shawarma
Pizza|260|11|400|u|pizza entera;pizza margarita;pizza barbacoa;pizza cuatro quesos;pizza carbonara
Porción de pizza|265|11|110|u|trozo de pizza;porcion de pizza;pizza en porcion;porciones de pizza;trozos de pizza
Taco|210|11|110|u|tacos;fajita;fajitas;quesadilla
Burrito|200|10|300|u|
Nachos con queso|300|9|250|r|nachos con guacamole
Rollito de primavera|220|6|80|u|rollito;rollitos
Pollo al curry|150|14|300|r|pollo tikka;pollo con almendras;pollo al limon;pollo tikka masala
Tallarines fritos|165|7|300|r|noodles;pad thai;tallarines chinos;yakisoba;ramen
Poke|150|8|400|u|poke bowl;poké
Quiche|280|9|150|r|
Falafel|330|13|20|u|
# --- salsas y grasas
Aceite de oliva|884|0|10|r|aceite;aove;chorro de aceite;chorrito de aceite
Mayonesa|680|1|15|r|mahonesa;alioli;ali oli;salsa rosa
Kétchup|100|1.2|15|r|ketchup;mostaza;salsa barbacoa;salsa de tomate
Tomate frito|80|1.5|60|r|salsa de tomate casera
Salsa de queso|250|7|50|r|salsa cabrales;salsa al cabrales;salsa roquefort;salsa de setas;salsa a la pimienta
Vinagre|20|0|10|r|vinagre balsamico;limon;especias
Salsa de soja|55|8|15|r|
# --- dulces y postres
Chocolate negro|560|8|20|r|onza de chocolate negro
Chocolate con leche|540|7.5|25|r|chocolate;onza de chocolate;kit kat;chocolatina
Bombón|540|7|11|u|ferrero;bombones
Helado|210|3.8|100|r|bola de helado;tarrina de helado;helado de chocolate
Helado de bombón|300|4|85|u|magnum;helado de cono;cono;cornete;bombon helado
Polo|80|0.2|75|u|
Tarta|330|5|120|r|trozo de tarta;tarta de chocolate;pastel;tarta de cumpleaños
Tarta de queso|320|6.5|130|r|cheesecake
Tarta de manzana|240|3|130|r|
Brownie|440|6|80|u|coulant
Tiramisú|290|6|130|r|
Mousse de chocolate|250|5|90|r|mousse
Casadielles|430|7|55|u|casadiella
Carbayón|450|9|90|u|carbayon;moscovita;moscovitas
Milhojas|380|5|110|u|hojaldre;palmera
Palmera de chocolate|500|6|120|u|
Turrón|510|11|30|r|turron de jijona;turron duro;turron de chocolate;turron blando
Polvorón|500|7|30|u|mantecado;polvorones;mantecados
Mazapán|460|10|25|u|mazapanes;figura de mazapan
Roscón de Reyes|370|7|110|r|roscon;roscon con nata;trozo de roscon;trozo de roscon con nata;roscon de nata
Torrija|250|6|110|u|
Gominolas|340|5|40|r|chuches;caramelos;chucherias;golosinas;caramelo
Fruta con yogur|75|2.5|250|r|
Capricho|250|3|200|u|dulce;postre
"""

NUMS = {"un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
        "nueve": 9, "diez": 10, "doce": 12, "docena": 12, "medio": 0.5, "media": 0.5, "par": 2, "doble": 2, "cuarto": 0.25}
TAM = {"grande": 1.4, "enorme": 1.7, "gigante": 1.7, "pequeno": 0.7, "pequena": 0.7, "peque": 0.7, "mini": 0.5,
       "mediano": 1, "mediana": 1, "normal": 1, "generoso": 1.4, "generosa": 1.4, "abundante": 1.4, "hermoso": 1.5}
UNID = {"g": 1, "gr": 1, "grs": 1, "gramo": 1, "ml": 1, "cc": 1, "cl": 10, "kg": 1000, "kilo": 1000, "l": 1000, "litro": 1000}
# medidas caseras en gramos (None = una ración o unidad de ese alimento)
MED = {"plato": None, "racion": None, "unidad": None, "pieza": None, "porcion": None, "trozo": None, "cacho": None,
       "filete": None, "bol": None, "cuenco": None, "tapa": 0.5, "pincho": 0.5, "media": None, "lata": None, "copa": None,
       "botella": None, "tarrina": None, "sobre": None, "bolsa": None, "rodaja": 30, "vaso": 220, "taza": 220,
       "cucharada": 12, "cuchara": 12, "cucharadita": 5, "chorro": 8, "chorrito": 6, "punado": 30, "loncha": 18,
       "rebanada": 35, "bola": 60, "onza": 10, "jarra": 500, "pinta": 500, "botellin": 250, "tercio": 330, "quinto": 200}
MED_DE = {("botella", "Vino"): 750, ("botella", "Agua"): 500, ("lata", "Cerveza"): 330, ("bolsa", "Patatas fritas de bolsa"): 150,
          ("loncha", "Queso curado"): 20, ("rebanada", "Pan de molde"): 28, ("loncha", "Panceta"): 15, ("copa", "Cerveza"): 330,
          ("bolsa", "Gominolas"): 100, ("cucharada", "Miel"): 20, ("cucharada", "Avena"): 10, ("cucharada", "Aceite de oliva"): 10,
          ("botella", "Sidra"): 700, ("vaso", "Vino"): 130, ("tableta", "Chocolate con leche"): 125}
# lo que pesa uno, para «3 aceitunas» o «10 almendras» (sin número, se cuenta una ración)
UNO = {"Aceitunas": 4, "Nueces": 5, "Almendras": 1.2, "Avellanas": 1.2, "Cacahuetes": 1, "Anacardos": 1.6, "Pistachos": 0.8,
       "Fresas": 15, "Cerezas": 8, "Uvas": 6, "Gambas": 12, "Mejillones": 8, "Sardinas": 40, "Boquerones": 12, "Arándanos": 2,
       "Boquerones fritos": 15, "Pimientos de padrón": 8, "Champiñones": 18, "Espárragos": 16, "Calamares a la romana": 18,
       "Gominolas": 5, "Chocolate negro": 10, "Chocolate con leche": 10, "Picos": 4, "Pasas": 1, "Chorizo a la sidra": 60,
       "Alcachofas": 60, "Encurtidos": 12, "Costillas": 45, "Panceta": 15, "Chuleta de cerdo": 130}
NADA = set("de del con y e a al la el los las en mas algo lo o para por mi su tipo casero casera unos unas poco poca plancha "
           "horno asado asada cocido cocida hervido hervida vapor brasa parrilla crudo cruda natural fresco fresca he tomado "
           "comido desayune desayuno comi cene comida cena merienda merende media hoy ayer luego despues tambien otro otra "
           "solo sola bien hecho hecha tomé tome fue era muy acompanado acompanada plato relleno rellena".split())
SEP = {",", ";", "+", "\n", "/"}


def norm(s):
    s = unicodedata.normalize("NFD", str(s).lower().replace("ñ", "\0"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").replace("\0", "n")


@functools.lru_cache(maxsize=8192)
def raiz(w):
    """Quita el plural: huevos→huevo, yogures→yogur, nueces→nuez."""
    if len(w) < 4 or not w.endswith("s") or w in ("tres", "seis", "mas", "gambas al"):
        return w
    if w in ("nueces", "arroces", "peces"):
        return w[:-3] + "z"
    if w.endswith("es") and len(w) > 4 and w[-3] in "lrndj":
        return w[:-2]
    return w[:-1]


def _clave(s):
    return tuple(raiz(w) for w in re.findall(r"[a-z0-9%]+", norm(s).replace("0,0", "00")))


def _cargar():
    foods, idx = [], {}
    for ln in TABLA.strip().splitlines():
        if ln.startswith("#") or not ln.strip():
            continue
        n, k, p, g, tipo, al = ln.split("|")
        f = {"name": n, "kcal": float(k), "prot": float(p), "g": float(g), "unit": "u" in tipo or "x" in tipo, "oil": "a" in tipo}
        if tipo == "x":     # el batido se da ya preparado: 1 cazo = unas 115 kcal y 23 g de proteína
            f.update(kcal=38, prot=7.7)
        foods.append(f)
        for a in [n] + [x for x in al.split(";") if x.strip()]:
            idx.setdefault(_clave(a), f)
    for f in foods:         # el nombre propio manda sobre el alias de otro
        idx[_clave(f["name"])] = f
    return foods, idx


FOODS, INDICE = _cargar()
LARGO = max(len(k) for k in INDICE)


def _tokens(texto):
    t = norm(texto).replace("0,0", "00").replace("½", " 1/2 ").replace("¼", " 1/4 ")
    t = re.sub(r"(\d)\s*(kcal|kg|gr?s?|ml|cl|cc|l)\b", r"\1 \2", t)
    return re.findall(r"\d+/\d+|\d+(?:[.,]\d+)?%?|[a-z]+|[,;+\n]", t)


def _num(tok):
    m = re.fullmatch(r"(\d+)/(\d+)", tok)
    if m and int(m[2]):
        return int(m[1]) / int(m[2])
    if re.fullmatch(r"\d+(?:[.,]\d+)?", tok):
        return float(tok.replace(",", "."))
    return NUMS.get(tok)


def estimar(texto, propios=None):
    """Devuelve {items, kcal, low, high, prot, unknown, notes}. `propios`: tus platos guardados."""
    idx = dict(INDICE)
    largo = LARGO
    for f in propios or []:
        k = _clave(f["name"])
        if k:
            idx[k] = {"name": f["name"], "kcal": f["kcal"], "prot": f.get("prot") or 0, "g": 100.0, "unit": True, "oil": False, "own": True}
            largo = max(largo, len(k))
    palabras = {w for k in idx for w in k if len(w) > 3}
    tk = _tokens(texto)
    items, unknown, notes, pend = [], [], [], []
    q = {"n": None, "g": None, "med": None, "tam": 1.0, "poco": False}
    limpio = dict(q)
    neg = False
    i = seg = 0      # seg: dónde empieza el trozo actual (entre comas)

    def cierra():
        if pend:
            unknown.append(" ".join(pend))
            pend.clear()

    def suelta():
        """«sushi 12 piezas»: una cantidad que quedó sin alimento detrás es del anterior."""
        if (q["n"] is not None or q["med"]) and items and not items[-1].get("fix"):
            m = items[-1]["q"]
            if m["n"] is None and m["g"] is None:
                m["n"], m["med"] = q["n"], q["med"]
                calcula(items[-1])

    def calcula(it):
        f, m = it["f"], it["q"]
        n = m["n"] if m["n"] is not None else 1
        if m["g"] is not None:
            g, e = m["g"], 0.12
        else:
            base = f["g"]
            if m["med"]:
                v = MED_DE.get((m["med"], f["name"]), MED.get(m["med"]))
                base = f["g"] if v is None and m["med"] in ("plato", "racion", "bol", "cuenco") or v is None and f["name"] not in UNO or f.get("own") else UNO[f["name"]] if v is None else f["g"] * v if v < 1 else v
            elif m["n"] is not None and m["n"] >= 1 and f["name"] in UNO:
                base = UNO[f["name"]]
            g, e = n * base * m["tam"] * (0.4 if m["poco"] else 1), 0.15 if f["unit"] else 0.25
        it.update(grams=g, kcal=g * f["kcal"] / 100 * it.get("mult", 1), prot=g * f["prot"] / 100, err=0.05 if f.get("own") else e)

    while i < len(tk):
        t = tk[i]
        if t in SEP:
            cierra()
            suelta()
            q = dict(limpio)
            seg = len(items)
            i += 1
            continue
        # 1) cantidades
        v = _num(t)
        nxt = tk[i + 1] if i + 1 < len(tk) else None
        es_nombre = any(tuple(raiz(w) for w in tk[i:i + n]) in idx for n in range(min(largo, len(tk) - i), 1, -1)) and not t[0].isdigit()
        if v is not None and not es_nombre:
            if nxt == "kcal" or nxt == "calorias" or nxt == "cal":
                i += 2
                # las calorías escritas a mano mandan: valen por todo lo que va desde la última coma
                j = max([n for n in range(i - 2) if tk[n] in SEP] + [-1]) + 1
                nombre = " ".join(tk[j:i - 2]).strip()
                del items[seg:]
                pend.clear()
                items.append({"f": {"name": (nombre or "comida").capitalize(), "unit": True, "oil": False}, "grams": None, "kcal": v,
                              "prot": 0, "err": 0.05, "q": dict(q), "fix": True})
                seg = len(items)
                q = dict(limpio)
                continue
            u = raiz(nxt) if nxt else None
            if u in UNID:
                g = v * UNID[u]
                sig = tk[i + 2] if i + 2 < len(tk) else None
                i += 2
                if (sig is None or sig in SEP or sig in ("y", "con")) and items and not pend and items[-1]["q"]["g"] is None and not items[-1].get("fix"):
                    items[-1]["q"]["g"] = g
                    calcula(items[-1])
                else:
                    cierra()
                    q["g"] = g
                continue
            cierra()
            q["n"] = (q["n"] or 1) * v if t in ("medio", "media", "par", "docena", "cuarto", "doble") else v
            i += 1
            continue
        if t == "sin":
            neg = True
            i += 1
            continue
        # 2) alimento: el nombre más largo que encaje
        hit = None
        for n in range(min(largo, len(tk) - i), 0, -1):
            k = tuple(raiz(w) for w in tk[i:i + n])
            if k in idx:
                hit = (idx[k], n, False)
                break
        r = raiz(t)
        if hit and hit[1] == 1 and r in MED and nxt in ("de", "del") and i + 2 < len(tk):
            hit = None       # «copa de vino», «lata de atún»: es una medida, no el alimento
        if not hit and r in MED and r not in NADA or not hit and r in ("plato", "tableta"):
            cierra()
            q["med"] = r
            i += 1
            continue
        if not hit and t in TAM or not hit and r in TAM:
            s = TAM.get(t, TAM.get(r))
            i += 1
            if q == limpio and items and not pend and not items[-1].get("fix"):
                items[-1]["q"]["tam"] *= s
                calcula(items[-1])
            else:
                q["tam"] *= s
            continue
        if not hit and r in ("frito", "frita", "empanado", "empanada", "rebozado", "rebozada") and items and not pend:
            it = items[-1]
            it["mult"] = 1.4
            it["f"] = dict(it["f"], name=it["f"]["name"] + " " + t)
            calcula(it)
            i += 1
            continue
        if not hit and t in ("poco", "poquito", "pizca"):
            q["poco"] = True
            i += 1
            continue
        if not hit and (t in NADA or r in NADA):
            if t in ("y", "con"):
                cierra()
            elif pend and t in ("de", "del", "al", "a", "la"):
                pend.append(t)
            i += 1
            continue
        if not hit and len(t) > 4 and r not in palabras:       # erratas: «lentejsa» → lentejas
            m = difflib.get_close_matches(r, palabras, 1, 0.84)
            if m and (m[0],) in idx:
                hit = (idx[(m[0],)], 1, True)
        if hit and pend and pend[-1] in ("de", "del", "al") and not neg:
            pend.extend(tk[i:i + hit[1]])        # «quinoto de setas»: las setas son parte de lo desconocido
            i += hit[1]
            continue
        if hit:
            f, n, dudoso = hit
            i += n
            if neg:
                neg = False
                q = dict(limpio)
                continue
            while pend and pend[-1] in ("de", "del", "al", "a", "la"):
                pend.pop()
            cierra()
            it = {"f": f, "q": q}
            calcula(it)
            if dudoso:
                it["err"] = 0.3
                notes.append(f"He leído «{t}» como {f['name'].lower()}.")
            items.append(it)
            q = dict(limpio)
            continue
        if neg:
            neg = False
            i += 1
            continue
        pend.append(t)
        i += 1
    while pend and pend[-1] in ("de", "del", "al", "a", "la"):
        pend.pop()
    cierra()
    suelta()

    kcal = sum(x["kcal"] for x in items)
    marg = math.sqrt(sum((x["kcal"] * x["err"]) ** 2 for x in items)) + 0.06 * kcal
    if any(x["f"].get("oil") for x in items) and not any(x["f"]["name"] in ("Aceite de oliva", "Mayonesa", "Mantequilla") for x in items):
        notes.append("¿Llevaba aceite? Una cucharada son unas 90 kcal: añádela si no la has puesto.")
    return {"items": [{"name": x["f"]["name"], "grams": None if x["grams"] is None or x["f"].get("own") else round(x["grams"]), "kcal": round(x["kcal"]),
                       "prot": round(x["prot"], 1)} for x in items],
            "kcal": round(kcal), "low": round(max(kcal - marg, 0)), "high": round(kcal + marg),
            "prot": round(sum(x["prot"] for x in items)), "unknown": unknown, "notes": notes}
