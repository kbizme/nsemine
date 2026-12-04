import traceback
import numpy as np
import pandas as pd
from datetime import datetime, timedelta







def process_stock_quote_data(quote_data: dict) -> dict:
    try:
        quote_data = quote_data.get('equityResponse')[0]
        processed_data = dict()

        _metadata = quote_data.get('metaData')
        if _metadata:
            symbol = _metadata.get('symbol')
            name = _metadata.get('companyName')
            series = _metadata.get('series')
            open = _metadata.get('open')
            high = _metadata.get('dayHigh')
            low = _metadata.get('dayLow')
            close = _metadata.get('closePrice')
            previous_close = _metadata.get('previousClose')
            change = _metadata.get('change')
            change_percentage = _metadata.get('pChange')

            processed_data['symbol'] = symbol
            processed_data['name'] = name
            processed_data['series'] = series
            processed_data['open'] = open
            processed_data['high'] = high
            processed_data['low'] = low
            processed_data['close'] = close
            processed_data['previous_close'] = previous_close
            processed_data['change'] = change
            processed_data['changepct'] = change_percentage
            
        _sec_info = quote_data.get('secInfo')
        if _sec_info:
            try:
                date_of_listing = datetime.strptime(_sec_info.get('listingDate'), '%d-%b-%Y %H:%M:%S').date()
                last_updated = datetime.strptime(quote_data.get('lastUpdateTime'), '%d-%b-%Y %H:%M:%S') or None
                sector = _sec_info.get('sector')
                industry = _sec_info.get('industryInfo')
                processed_data['date_of_listing'] = date_of_listing
                processed_data['datetime'] = last_updated
                processed_data['sector'] = sector
                processed_data['industry'] = industry
                
            except Exception:
                pass        

        _price_info = quote_data.get('priceInfo')
        if _price_info:
            circuits = _price_info.get('priceBand')
            circuits_price = circuits.split('-') if circuits else None
            year_high = _price_info.get('yearHigh')
            year_low = _price_info.get('yearLow')
            if circuits_price:
                processed_data['upper_circuit'] = float(circuits_price[0])
                processed_data['lower_circuit'] = float(circuits_price[1])
            processed_data['year_high'] = year_high
            processed_data['year_low'] = year_low
            
        _trade_info = quote_data.get('tradeInfo')
        if _trade_info:
            volume = _trade_info.get('totalTradedVolume') or _trade_info.get('quantitytraded')  
            processed_data['volume'] = volume
        
        # close price fallback during market hours
        if not processed_data.get('close'):
            processed_data['close'] = processed_data.get('previous_close', 0) + processed_data.get('change', 0)
            
        return processed_data
    except Exception:
        return quote_data


def convert_ticks_to_ohlc(data: pd.DataFrame, interval: int, require_validation: bool = False):
    try:
        if not isinstance(data,pd.DataFrame):
            try:
                df = pd.DataFrame(data)
            except Exception:
                raise ValueError("Invalid Input Data")
        if not isinstance(interval, int):
            try:
                interval = int(interval)
            except ValueError:
                print("Interval(minutes) must be interger or String value.")

        df = data.copy()
        if require_validation:
            if not pd.api.types.is_datetime64_dtype(df['datetime']):
                df['datetime'] = pd.to_datetime(df['datetime'], unit='ms')
            df = df[(df['datetime'].dt.time >= pd.to_datetime('09:15:00').time()) & \
                    (df['datetime'].dt.time < pd.to_datetime('15:30:00').time())]

        df = df.set_index('datetime')
        df['price'] = df['price'].astype('float')
        df = df['price'].resample(rule=pd.Timedelta(minutes=interval), origin='start').agg(['first', 'max', 'min', 'last']).rename(columns={'first':'open', 'max': 'high', 'min': 'low', 'last':'close'})
        df.reset_index(inplace=True)
        return df
    except Exception as e:
        print(f'ERROR! - {e}\n')
        traceback.print_exc()
        return data

    
def process_aud(df:pd.DataFrame) -> pd.DataFrame:
    try:
        df = df[['symbol', 'series', 'lastPrice', 'previousClose', 'change', 'pchange', 'totalTradedVolume', 'totalTradedValue', 'totalMarketCap']].copy()
        df.rename(axis=1, inplace=True, mapper={'lastPrice':'close', 'previousClose': 'previous_close', 'pchange':'changepct', 'totalTradedVolume': 'volume', 'totalTradedValue': 'traded_value_cr','totalMarketCap': 'market_cap_cr'})
        df['change'] = np.round(df['change'], 2)
        df['changepct'] = np.round(df['changepct'], 2)
        df['market_cap_cr'] = np.round(df['market_cap_cr'], 2)
        df['traded_value_cr'] = np.round(df['traded_value_cr'], 2)
        df['volume'] = np.int64(df['volume'] * 1_00000)
        return df
    except:
        return df


def _historical_datetime_ist(value: datetime) -> datetime:
    """Return a naive datetime expressed in NSE local time (Asia/Kolkata)."""
    from zoneinfo import ZoneInfo

    ist = ZoneInfo("Asia/Kolkata")
    if value.tzinfo is None:
        return value
    return value.astimezone(ist).replace(tzinfo=None)


def remove_pre_and_post_market_prices_from_df(
    df: pd.DataFrame, unit: str = 'ms', interval: int = 1
) -> pd.DataFrame:
    """Keep intraday chart points within the NSE regular session [09:15, 15:30)."""
    if not isinstance(df, pd.DataFrame) or df.empty:
        return df.copy() if isinstance(df, pd.DataFrame) else df
    if 'datetime' not in df.columns:
        raise KeyError("Historical data must contain a 'datetime' column")

    result = df.copy()
    if not pd.api.types.is_datetime64_any_dtype(result['datetime']):
        result['datetime'] = pd.to_datetime(result['datetime'], unit=unit, errors='coerce')
    result = result.dropna(subset=['datetime'])
    clock = result['datetime'].dt.time
    market_open = pd.Timestamp('09:15:00').time()
    market_close = pd.Timestamp('15:30:00').time()
    return result.loc[(clock >= market_open) & (clock < market_close)].copy()


def process_historical_chart_response(
    df: pd.DataFrame,
    interval: int | str,
    start_datetime: datetime,
    end_datetime: datetime,
) -> pd.DataFrame:
    """Normalize NSE chart payloads into consistent daily, weekly, monthly, or intraday candles.

    NSE's intraday chart timestamps mark the end of a candle. They are shifted
    back to the candle's opening minute and filtered to the regular session.
    Weekly/monthly timestamps are canonicalized to the period start because
    NSE may return the final candle timestamp at a period's last trading date
    and may include extra points within a period.
    """
    columns = ['time', 'open', 'high', 'low', 'close', 'volume']
    if not isinstance(df, pd.DataFrame):
        raise TypeError("df must be a pandas DataFrame")
    missing = [column for column in columns if column not in df.columns]
    if missing:
        raise KeyError(f"Historical response is missing columns: {missing}")

    result = df[columns].copy().rename(columns={'time': 'datetime'})
    result['datetime'] = pd.to_datetime(result['datetime'], unit='ms', errors='coerce')
    result = result.dropna(subset=['datetime']).sort_values('datetime', kind='stable').reset_index(drop=True)
    if result.empty:
        return result

    interval_code = str(interval).strip().upper()
    start = _historical_datetime_ist(start_datetime)
    end = _historical_datetime_ist(end_datetime)
    if start > end:
        raise ValueError("start_datetime must be earlier than or equal to end_datetime")

    if interval_code == 'D':
        start_date, end_date = start.date(), end.date()
        dates = result['datetime'].dt.date
        result = result.loc[(dates >= start_date) & (dates <= end_date)].copy()
        return result.reset_index(drop=True)

    if interval_code in {'W', 'M'}:
        # NSE weekly/monthly timestamps can be the first or last trading date
        # of a period. Expose stable chart-period identities to callers.
        frequency = 'W-SUN' if interval_code == 'W' else 'M'
        periods = result['datetime'].dt.to_period(frequency)
        period_start = periods.dt.start_time
        period_end = periods.dt.end_time
        start_day = pd.Timestamp(start.date())
        end_day = pd.Timestamp(end.date())
        overlaps_request = (period_end >= start_day) & (period_start <= end_day)
        result = result.loc[overlaps_request].copy()
        periods = periods.loc[overlaps_request]
        result['datetime'] = periods.dt.start_time.to_numpy()
        result = result.drop_duplicates(subset=['datetime'], keep='first')
        return result.reset_index(drop=True)

    if interval_code.isdigit():
        minutes = int(interval_code)
        if minutes <= 0:
            raise ValueError("Intraday interval must be a positive number of minutes")
    else:
        raise ValueError(f"Unsupported historical interval: {interval!r}")

    # The endpoint marks the end of the candle, using the last second of its
    # interval. Shift it to the candle start (e.g. 09:29:59 -> 09:15 for 15m).
    result = remove_pre_and_post_market_prices_from_df(result, interval=minutes)
    offset_seconds = minutes * 60 - 1
    result['datetime'] = result['datetime'] - pd.to_timedelta(offset_seconds, unit='s')

    # NSE timestamps can land on either :00 or :01 after the shift. Values
    # beyond :01 belong to the next minute; normalize without per-row apply.
    adjusted_seconds = result['datetime'].dt.second
    result['datetime'] = result['datetime'].dt.floor('min') + pd.to_timedelta(
        (adjusted_seconds > 1).astype('int64'), unit='min'
    )

    # Enforce session bounds again after converting endpoint close-times to
    # candle-open-times, and retain only candles overlapping the requested range.
    open_time = pd.Timestamp('09:15:00').time()
    close_time = pd.Timestamp('15:30:00').time()
    clock = result['datetime'].dt.time
    result = result.loc[(clock >= open_time) & (clock < close_time)].copy()
    interval_end = result['datetime'] + pd.to_timedelta(minutes, unit='min')
    result = result.loc[(interval_end > start) & (result['datetime'] <= end)].copy()
    return result.reset_index(drop=True)


def aggregate_intraday_candles(
    df: pd.DataFrame,
    interval: int,
    start_datetime: datetime,
    end_datetime: datetime,
) -> pd.DataFrame:
    """Aggregate aligned 5-minute candles into session-anchored intraday bars.

    Every session is anchored at 09:15 IST. The final candle may be shorter
    than the requested interval when the interval does not divide the 375-minute
    NSE session (for example, the final 60-minute bar starts at 15:15). Missing
    source candles are not filled or interpolated.
    """
    columns = ["datetime", "open", "high", "low", "close", "volume"]
    if not isinstance(df, pd.DataFrame):
        raise TypeError("df must be a pandas DataFrame")
    missing = [column for column in columns if column not in df.columns]
    if missing:
        raise KeyError(f"Intraday data is missing columns: {missing}")
    if isinstance(interval, bool):
        raise ValueError("interval must be a positive multiple of 5 minutes")
    try:
        minutes = int(interval)
    except (TypeError, ValueError):
        raise ValueError("interval must be a positive multiple of 5 minutes")
    if minutes < 5 or minutes % 5:
        raise ValueError("interval must be a positive multiple of 5 minutes")

    start = _historical_datetime_ist(start_datetime)
    end = _historical_datetime_ist(end_datetime)
    if start > end:
        raise ValueError("start_datetime must be earlier than or equal to end_datetime")
    if df.empty:
        return pd.DataFrame(columns=columns)

    column_name = df.columns.name
    result = df[columns].copy()
    result["datetime"] = pd.to_datetime(result["datetime"], errors="coerce")
    result = result.dropna(subset=["datetime"]).sort_values("datetime", kind="stable")
    result = result.drop_duplicates(subset=["datetime"], keep="last")

    market_open = pd.Timestamp("09:15:00").time()
    market_close = pd.Timestamp("15:30:00").time()
    clock = result["datetime"].dt.time
    result = result.loc[(clock >= market_open) & (clock < market_close)].copy()
    if result.empty:
        return pd.DataFrame(columns=columns)

    # Calculate each bar's offset from that session's 09:15 opening time.
    session_open = result["datetime"].dt.normalize() + pd.Timedelta(hours=9, minutes=15)
    elapsed_minutes = (result["datetime"] - session_open).dt.total_seconds() // 60
    bucket_minutes = (elapsed_minutes // minutes) * minutes
    result["_bucket"] = session_open + pd.to_timedelta(bucket_minutes, unit="min")

    result = (
        result.groupby("_bucket", sort=True)
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
        )
        .reset_index()
        .rename(columns={"_bucket": "datetime"})
    )

    # Retain bars overlapping the requested range. Cap the effective bar end
    # at 15:30 so a partial final session candle is handled correctly.
    bar_end = result["datetime"] + pd.to_timedelta(minutes, unit="min")
    session_close = result["datetime"].dt.normalize() + pd.Timedelta(hours=15, minutes=30)
    bar_end = bar_end.where(bar_end < session_close, session_close)
    result = result.loc[
        (bar_end > pd.Timestamp(start)) & (result["datetime"] <= pd.Timestamp(end))
    ]
    result = result[columns].reset_index(drop=True)
    result.columns.name = column_name
    return result



def process_movers_data(data):
    try:
        df = pd.DataFrame(data['data'])
        df['change'] = round(df['ltp'] - df['prev_price'], 2)
        df = df[['symbol', 'series', 'open_price', 'high_price', 'low_price', 'ltp', 
                'prev_price', 'change', 'perChange', 'trade_quantity', 'turnover']]
        df.rename(columns={'open_price': 'open', 'high_price': 'high', 'low_price': 'low', 'ltp': 'close',
                        'prev_price': 'previous_close', 'perChange': 'changepct', 'trade_quantity': 'volume'}, inplace=True)
        df['turnover'] = round(df['turnover'] * 1_00_000, 2)
        return df
    except:
        return data
    



def process_option_chain_response(raw_data: dict) -> pd.DataFrame:
    """
    Parses and flattens NSE option chain v3 raw response into a proper Pandas DataFrame.
    """
    if not raw_data or "records" not in raw_data or "data" not in raw_data["records"]:
        return pd.DataFrame()

    records_data = raw_data["records"].get("data", [])
    rows = []

    for item in records_data:
        strike_price = item.get("strikePrice")
        expiry_date = item.get("expiryDates")

        ce_data = item.get("CE") or {}
        pe_data = item.get("PE") or {}

        spot_price = float(
            ce_data.get("underlyingValue") or pe_data.get("underlyingValue") or 0.0
        )

        def extract_option_data(opt_dict: dict, prefix: str) -> dict:
            return {
                f"{prefix}_oi": int(opt_dict.get("openInterest") or 0),
                f"{prefix}_oi_change": int(opt_dict.get("changeinOpenInterest") or 0),
                f"{prefix}_oi_changepct": float(opt_dict.get("pchangeinOpenInterest") or 0.0),
                f"{prefix}_volume": int(opt_dict.get("totalTradedVolume") or 0),
                f"{prefix}_iv": float(opt_dict.get("impliedVolatility") or 0.0),
                f"{prefix}_ltp": float(opt_dict.get("lastPrice") or 0.0),
                f"{prefix}_change": float(opt_dict.get("change") or 0.0),
                f"{prefix}_changepct": float(opt_dict.get("pChange") or 0.0),
                f"{prefix}_top_bid_price": float(opt_dict.get("buyPrice1") or 0.0),
                f"{prefix}_top_bid_qty": int(opt_dict.get("buyQuantity1") or 0),
                f"{prefix}_top_ask_price": float(opt_dict.get("sellPrice1") or 0.0),
                f"{prefix}_top_ask_qty": int(opt_dict.get("sellQuantity1") or 0),
                f"{prefix}_total_bid_qty": int(opt_dict.get("totalBuyQuantity") or 0),
                f"{prefix}_total_ask_qty": int(opt_dict.get("totalSellQuantity") or 0),
                f"{prefix}_symbol": opt_dict.get("identifier"),
            }

        row = {
            "expiry_date": expiry_date,
            "spot_price": spot_price,
            "strike_price": strike_price,
        }
        row.update(extract_option_data(ce_data, "ce"))
        row.update(extract_option_data(pe_data, "pe"))

        rows.append(row)

    df = pd.DataFrame(rows)

    if df.empty:
        return df

    int_cols = [
        col for col in df.columns 
        if any(keyword in col for keyword in ["_oi", "_volume", "_qty"])
    ]
    df[int_cols] = df[int_cols].astype("int64")

    # vectorized rounding of all float columns to 2 decimal places
    float_cols = df.select_dtypes(include=["float64", "float32"]).columns
    df[float_cols] = df[float_cols].round(2)

    return df




def process_index_constituents_data(data: dict, stats: bool = False) -> pd.DataFrame:
    """
    Processes NSE index constituents API response dictionary into a cleaned pandas DataFrame.
    """
    if not isinstance(data, dict):
        raise TypeError(f"Expected input type 'dict', got '{type(data).__name__}' instead.")

    payload = data.get('data')
    if not isinstance(payload, dict):
        raise ValueError("Invalid payload structure: Root key 'data' is missing or not a dictionary.")

    records = payload.get('data')
    if not isinstance(records, list) or not records:
        raise ValueError("No valid constituents list found under 'data.data'.")

    df = pd.DataFrame(records)
    if 'priority' not in df.columns:
        raise KeyError("Required filtering column 'priority' is missing from data records.")

    df = df[df['priority'] == 0].copy()
    if df.empty:
        raise ValueError("No records remaining after filtering for priority == 0.")

    # column mapping
    mapping = {
        'lastUpdateTime': 'datetime', 
        'symbol': 'symbol', 
        'companyName': 'name', 
        'open': 'open', 
        'dayHigh': 'high', 
        'dayLow': 'low',
        'lastPrice': 'close', 
        'previousClose': 'previous_close', 
        'change': 'change', 
        'pChange': 'changepct',
        'totalTradedVolume': 'volume', 
        'totalTradedValue': 'turnover', 
        'yearHigh': 'year_high', 
        'yearLow': 'year_low', 
        'perChange365d': 'changepct_year', 
        'perChange30d': 'changepct_month',
    }

    missing_cols = [col for col in mapping.keys() if col not in df.columns]
    if missing_cols:
        raise KeyError(f"Missing expected columns in API response: {missing_cols}")

    df = df[list(mapping.keys())].rename(columns=mapping)

    df['datetime'] = pd.to_datetime(df['datetime'], errors='coerce')
    df['name'] = df['name'].astype(str).str.title()

    if stats:
        return df, payload.get('aduCount', {})

    return df



def normalize_financial_df(series: pd.Series) -> pd.Series:
    """
    Robustly strips text suffixes and formatting commas from a Series.
    Splits by whitespace to isolate the first component, clears commas,
    and returns a clean float Series.
    """
    try:
        if not isinstance(series, pd.Series):
            raise TypeError("The passed 'series' argument must be of pd.Series type.")
        s_str = series.astype(str).str.strip()
        clean_num = s_str.str.split(n=1).str[0].str.replace(",", "", regex=False)
        return pd.to_numeric(clean_num, errors="coerce")
    
    except Exception:
        print('Normalization failed for the given series.')
        return series

