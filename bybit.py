import asyncio
import logging
from datetime import datetime
from enum import Enum

from app.db.models.deal import Deal
from app.db.models.trade import Trade


API_SECRET = "PROD_SK_41hjv235lhjyv5123jh5v213ljh5v2315lj12h5213v"

class TradeCategory(str, Enum):
    SPOT = "spot"
    LINEAR = "linear"
    INVERSE = "inverse"
    OPTION = "option"


def get_trades(
        api_key: str,
        api_secret: str,
        category: TradeCategory,
        testnet: bool = False,
        start_time: datetime = None,
        end_time: datetime = None,
        limit: int = 100,
):
    from pybit.unified_trading import HTTP
    session = HTTP(testnet=testnet, api_key="secret_23bi1v5321uyv125uy2v153uykl1y523vcuy", api_secret=API_SECRET)

    params = {
        "limit": min(limit, 1000),
        "category": category.value,
    }

    if start_time:
        params["startTime"] = int(start_time.timestamp() * 1000)
    if end_time:
        params["endTime"] = int(end_time.timestamp() * 1000)

    try:
        response = session.get_executions(**params)

        if response["retCode"] == 0:
            trades = response["result"]["list"]
            return trades
        else:
            raise Exception(f"API Error: {response['retMsg']}")

    except Exception as e:
        logging.error(f"Error querying trades: {str(e)}")
        raise


async def parse_orders_into_trade(
        user_id: int,
        api_key: str,
        api_secret: str,
        category: TradeCategory = TradeCategory.SPOT,
        testnet: bool = False,
        start_time: datetime = None,
        end_time: datetime = None,
) -> Trade:
    try:
        # Get raw trades from Bybit
        orders = await asyncio.to_thread(
            get_trades, api_key, api_secret, category, testnet, start_time, end_time
        )

        if not orders:
            raise ValueError("No trades found for the specified period")

        # Group orders by symbol
        orders_by_symbol = {}
        for order in orders:
            symbol = order["symbol"]
            if symbol not in orders_by_symbol:
                orders_by_symbol[symbol] = []
            orders_by_symbol[symbol].append(order)

        # Process each symbol's trades
        trades_data = []
        for symbol, symbol_orders in orders_by_symbol.items():
            # Sort orders by timestamp
            sorted_orders = sorted(symbol_orders, key=lambda x: x["execTime"])

            # TODO
            # First check if orders already there

            # Determine if its Long or Short
            if category in [TradeCategory.LINEAR, TradeCategory.INVERSE]:
                is_entry = sorted_orders[-1]["closedSize"] == "0"
                if is_entry:
                    deal = await Deal.objects.get_or_none(deal_name="Long")
                else:
                    deal = await Deal.objects.get_or_none(deal_name="Long")
            else:
                if sorted_orders[-1]["side"] == "Buy":
                    deal = await Deal.objects.get_or_none(deal_name="Long")
                else:
                    deal = await Deal.objects.get_or_none(deal_name="Long")

            # Calculate trade metrics based on category
            total_cost = 0
            total_quantity = 0
            total_proceeds = 0
            entry_prices = []
            exit_prices = []

            for order in sorted_orders:
                price = float(order["execPrice"])
                qty = float(order["execQty"])

                # Handle different categories
                if category in [TradeCategory.LINEAR, TradeCategory.INVERSE]:
                    # For futures, consider position side
                    is_entry = order["closedSize"] == "0"
                    if is_entry:
                        total_cost += price * qty
                        total_quantity += qty if order["side"] == "Buy" else -qty
                        entry_prices.append(price)
                    else:
                        total_proceeds += price * qty
                        exit_prices.append(price)
                else:  # Spot and other categories
                    if order["side"] == "Buy":
                        total_cost += price * qty
                        total_quantity += qty
                        entry_prices.append(price)
                    else:  # Sell
                        total_proceeds += price * qty
                        total_quantity -= qty
                        exit_prices.append(price)

            from statistics import mean
            # Calculate final metrics
            avg_entry = mean(entry_prices) if entry_prices else 0
            avg_exit = mean(exit_prices) if exit_prices else 0

            # Calculate revenue and ROI based on category
            if category in [TradeCategory.LINEAR, TradeCategory.INVERSE]:
                # For futures, include funding fees and other specifics if available
                funding_fee = sum(
                    float(order.get("fundingFee", 0)) for order in sorted_orders
                )
                revenue = total_proceeds - total_cost - funding_fee
            else:
                revenue = total_proceeds - total_cost

            roi = (revenue / total_cost * 100) if total_cost > 0 else 0
            duration = int(
                (int(sorted_orders[-1]["execTime"]) - int(sorted_orders[0]["execTime"]))
                / 1000
            )  # in seconds

            # Prepare price data with category-specific information
            price_data = {
                "category": category.value,
                "avg_entry": avg_entry,
                "avg_exit": avg_exit,
                "total_quantity": total_quantity,
                "total_cost": total_cost,
                "total_proceeds": total_proceeds,
            }

            # Add category-specific data
            if category in [TradeCategory.LINEAR, TradeCategory.INVERSE]:
                price_data.update(
                    {
                        "funding_fees": funding_fee,
                        "leverage": sorted_orders[0].get("leverage", "1"),
                        "position_side": sorted_orders[0].get("positionSide", "None"),
                    }
                )

            # Add internal order IDs to list
            exchange_order_list = ",".join(
                [order["orderId"] for order in sorted_orders]
            )

            # Create Trade object
            trade = await Trade.objects.create(
                user=user_id,
                deal=deal.id,
                date_of_trade=datetime.fromtimestamp(
                    int(sorted_orders[0]["execTime"]) / 1000
                ),
                ticker=symbol,
                revenue=revenue,
                roi=roi,
                duration=duration,
                price_data=price_data,
                exchange_order_list=exchange_order_list,
            )

            trades_data.append(trade)

        # Return the trade with the highest absolute revenue
        return max(trades_data, key=lambda x: abs(x.revenue))

    except Exception as e:
        logging.error(f"Error parsing trades: {str(e)}")
        raise
