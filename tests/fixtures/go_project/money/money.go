// Package money converts prices.
package money

import "math"

// Currency is the only one the shop sells in.
var Currency = "EUR"

var rates = map[string]float64{}

func init() {
	rates["EUR"] = 1
}

// ToCents rounds a price to whole cents.
func ToCents(price float64) int {
	return int(math.Round(price * 100))
}

// Rate is the exchange rate to euros.
func Rate(currency string) float64 {
	return rates[currency]
}
