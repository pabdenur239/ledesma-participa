import 'package:flutter_test/flutter_test.dart';
import 'package:ledesma_participa_app/screens/busqueda_screen.dart';

void main() {
  test('los textos del índice web se muestran sin códigos HTML', () {
    expect(textoPlano('Itatí: &#x27;Es duro&#39; &amp; &quot;grave&quot;'), 'Itatí: \'Es duro\' & "grave"');
    expect(textoPlano('A & B sin código'), 'A & B sin código');
  });
}
