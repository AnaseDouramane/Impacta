package cart_test

import (
	"fmt"

	"example.com/shop/cart"
)

func ExampleCount() {
	fmt.Println(cart.Count([]float64{1, 2, 3}))
	// Output: 3
}
