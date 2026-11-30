const int LED1_PIN = 2;
const int LED2_PIN = 4;
const int PHOTODIODE_PIN = A0;

void setup() {
    pinMode(LED1_PIN, OUTPUT);
    pinMode(LED2_PIN, OUTPUT);
    Serial.begin(115200);
}

void loop() {
    int n1 = analogRead(PHOTODIODE_PIN);

    // 1. Red pulse + settle
    digitalWrite(LED1_PIN, HIGH);
    delayMicroseconds(1400);
    int r = analogRead(PHOTODIODE_PIN);
    digitalWrite(LED1_PIN, LOW);
    delayMicroseconds(1400); // Let photodiode/op-amp discharge back to baseline!

    // 2. Ambient 2 (should now match n1 closely)
    int n2 = analogRead(PHOTODIODE_PIN);

    // 3. IR pulse + settle
    digitalWrite(LED2_PIN, HIGH);
    delayMicroseconds(1400);
    int ir = analogRead(PHOTODIODE_PIN);
    digitalWrite(LED2_PIN, LOW);
    delayMicroseconds(1400); // Discharge before next loop's n1

    Serial.print("N1,"); Serial.print(n1);
    Serial.print(",R,"); Serial.print(r);
    Serial.print(",N2,"); Serial.print(n2);
    Serial.print(",IR,"); Serial.println(ir);
}


