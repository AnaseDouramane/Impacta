package cart

import "testing"

func items() []float64 {
	return []float64{1.5, 2.25}
}

func TestTotal(t *testing.T) {
	if got := Total(items()); got != 375 {
		t.Fatalf("Total = %d", got)
	}
}

func TestCount(t *testing.T) {
	if got := Count(items()); got != 2 {
		t.Fatalf("Count = %d", got)
	}
}
