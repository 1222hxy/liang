import { reactive } from 'vue'

// Holds live order-book depth (bids/asks). Grouping/rendering is delegated to the
// shared OrderBookWidget; this composable just owns the reactive snapshot state.
export function useOrderBook() {
  const orderBook = reactive({ bids: [], asks: [] })

  function setDepth(bids, asks) {
    orderBook.bids = bids || []
    orderBook.asks = asks || []
  }

  function reset() {
    orderBook.bids = []
    orderBook.asks = []
  }

  return { orderBook, setDepth, reset }
}
