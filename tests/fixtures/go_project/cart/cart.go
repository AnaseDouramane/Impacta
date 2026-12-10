// Package cart adds up what is in the cart.
package cart

import "example.com/shop/money"

// Total is the price of every item, in cents.
func Total(prices []float64) int {
	total := 0
	for _, price := range prices {
		total += money.ToCents(price)
	}
	return total
}

// Count is the number of items.
func Count(prices []float64) int {
	return len(prices)
}
