package money

import "testing"

func TestToCents(t *testing.T) {
	if got := ToCents(1.234); got != 123 {
		t.Fatalf("ToCents(1.234) = %d", got)
	}
}

func TestCurrency(t *testing.T) {
	if Currency != "EUR" {
		t.Fatal(Currency)
	}
}
