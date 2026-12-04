from nsemine.bin import scraper, header
from nsemine.utilities import urls, utils
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import pandas as pd
import traceback
import base64
import urllib.parse
from nsemine.utilities.cache import cache



_SUPPORTED_INTRADAY_INTERVALS = {"1", "5", "10", "15", "30", "60"}
_SUPPORTED_CALENDAR_INTERVALS = {"D", "W", "M"}

def __normalize_historical_interval(interval: int | str) -> str:
    """Return a canonical supported interval or raise ValueError."""
    normalized = str(interval).strip().upper()
    if normalized not in (_SUPPORTED_INTRADAY_INTERVALS | _SUPPORTED_CALENDAR_INTERVALS):
        raise ValueError(
            f"Unsupported historical interval: {interval!r}. "
            "Supported intervals are 1, 5, 10, 15, 30, 60 minutes, D, W and M."
        )
    return normalized



@cache
def get_stock_historical_data(stock_symbol: str, 
                            start_datetime: datetime, 
                            end_datetime: datetime = datetime.now(), 
                            interval: int | str = 'D', 
                            raw: bool = False) -> pd.DataFrame | dict | None:
    """
    Fetch historical OHLCV data for an NSE-listed equity.

    Supported intervals are 1, 5, 10, 15, 30 and 60 minutes, or 'D' (Daily),
    'W' (Weekly) and 'M' (Monthly). Three-minute candles are not supported.
    Processed intervals above 5 minutes are aggregated from aligned 5-minute
    candles so each session's bars begin at 09:15 IST.
    
    
    Args:
        symbol (str): The stock symbol (e.g., "TCS" etc).
        start_datetime (datetime.datetime): The start datetime for the historical data.
        end_datetime (datetime.datetime, optional): The end datetime for the historical data. Defaults to the current datetime.
        interval (int or str, optional): Intraday minutes (1, 5, 10, 15, 30, 60) or 'D', 'W', 'M'. Defaults to 'D'. Three-minute candles are not supported.
        raw (bool, optional): If True, returns the raw data without processing. If False, returns processed data. Defaults to False.
    
    Returns:
        data ([pd.DataFrame | dict | None]) : A Pandas DataFrame containing the historical stock data. If you pass raw=True,
        then you will get the data in dictionary format. Returns None If any error occurs during data fetching or processing.
    
    Example:
        - To get the daily interval data.
        >>> df = get_stock_historical_data('TCS', datetime(2025, 1, 1), datetime.now(), interval='D')
    
        - To get 5-minute interval data.
        >>> df = get_stock_historical_data('INFY', datetime(2025, 1, 1), datetime.now(), interval='5')
    """
    try:
        try:
            __normalize_historical_interval(interval)
        except ValueError as exc:
            print(exc)
            return None
        search_result = __get_script_token(symbol=stock_symbol)

        if not search_result:
            raise ValueError("An error occurred. Token not found.")
        
        # unpacking the tuple
        symbol, token, symbol_type = search_result
        
        return __fetch_historical_data(symbol=symbol,
                                    token=token,
                                    start_datetime=start_datetime,
                                    end_datetime=end_datetime,
                                    interval=interval,
                                    symbol_type=symbol_type,
                                    raw=raw)
        
    except Exception as e:
        print(f'ERROR! - {e}\n')
        traceback.print_exc()
        return None



@cache
def get_index_historical_data(index: str, 
                        start_datetime: datetime, 
                        end_datetime: datetime = datetime.now(), 
                        interval: int | str = 'D', 
                        raw: bool = False) -> pd.DataFrame | dict | None:
    """
    Fetch historical OHLCV data for an NSE index.

    Supported intervals are 1, 5, 10, 15, 30 and 60 minutes, or 'D' (Daily),
    'W' (Weekly) and 'M' (Monthly). Three-minute candles are not supported.
    Processed intervals above 5 minutes are aggregated from aligned 5-minute
    candles so each session's bars begin at 09:15 IST.
    

    Args:
        index (str): The index name (e.g., "NIFTY 50, NIFTY BANK" etc).
        start_datetime (datetime.datetime): The start datetime for the historical data.
        end_datetime (datetime.datetime, optional): The end datetime for the historical data. Defaults to the current datetime.
        interval (int or str, optional): Intraday minutes (1, 5, 10, 15, 30, 60) or 'D', 'W', 'M'. Defaults to 'D'. Three-minute candles are not supported.
        raw (bool, optional): If True, returns the raw data without processing. If False, returns processed data. Defaults to False.

    Returns:
        data (Union[pd.DataFrame, dict, None]) : A Pandas DataFrame containing the historical data. If you pass raw=True,
        then you will get the data in dictionary format. Returns None If any error occurs during data fetching or processing.


    Example:
        - To get the daily interval data.
        >>> df = get_index_historical_data('NIFTY 50', datetime(2025, 1, 1), datetime.now(), interval='D')

        - To get 5-minute interval data.
        >>> df = get_index_historical_data('NIFTY BANK', datetime(2025, 1, 1), datetime.now(), interval=5)
    """
    try:
        try:
            __normalize_historical_interval(interval)
        except ValueError as exc:
            print(exc)
            return None
        search_result = __get_script_token(symbol=index)
        if not search_result:
            raise ValueError("An error occurred. Token not found.")
        
        # unpacking the tuple
        symbol, token, symbol_type = search_result
        
        return __fetch_historical_data(symbol=symbol,
                                    token=token,
                                    start_datetime=start_datetime,
                                    end_datetime=end_datetime,
                                    interval=interval,
                                    symbol_type=symbol_type,
                                    raw=raw)
        
    except Exception as e:
        print(f'ERROR! - {e}\n')
        traceback.print_exc()
        return None



# ---------------------------------------------#
#               Private Functions              #
# ---------------------------------------------#

def __fetch_historical_data(symbol: str, 
                           token: str,
                           start_datetime: datetime, 
                           end_datetime: datetime, 
                           interval: int | str = 'D',
                           symbol_type: str = 'Index',
                           raw: bool = False,
                           ):
    try:
        interval_code = __normalize_historical_interval(interval)
        is_intraday = interval_code in _SUPPORTED_INTRADAY_INTERVALS
        requested_minutes = int(interval_code) if is_intraday else None

        # NSE's native 10/15/30/60-minute candles are not consistently aligned
        # to the 09:15 session open. Building those intervals from NSE's correctly
        # aligned 5-minute candles instead of merely shifting their timestamps.
        aggregate_from_five_minutes = (
            is_intraday and not raw and requested_minutes > 5
        )
        source_interval = 5 if aggregate_from_five_minutes else requested_minutes
        request_start_datetime = (
            start_datetime - timedelta(minutes=requested_minutes)
            if aggregate_from_five_minutes else start_datetime
        )

        chart_type = interval_code if not is_intraday else 'I'
        time_interval = __normalize_interval(source_interval) if is_intraday else 1

        # backwards to collect every source candle needed for the first target bar.
        original_from = __to_epoch_seconds(start_datetime, intraday=is_intraday)
        to_timestamp = __to_epoch_seconds(end_datetime, intraday=is_intraday)
        if original_from > to_timestamp:
            raise ValueError("start_datetime must be earlier than or equal to end_datetime")

        from_timestamp = __to_epoch_seconds(request_start_datetime, intraday=is_intraday)

        payload = {
            'chartType': chart_type,
            'fromDate': from_timestamp,
            'symbol': f'{symbol}-EQ' if symbol_type.lower() == 'equity' else symbol,
            'symbolType': symbol_type,
            'timeInterval': time_interval,
            'toDate': to_timestamp,
            'token': token,
        }

        resp = scraper.get_request(url=urls.nse_chart_url, params=payload, headers=header.default_headers)

        try:
            raw_data = resp.json()
        except Exception:
            return None

        if raw:
            return raw_data

        if not isinstance(raw_data, dict) or not raw_data.get('data'):
            print(f'No Data Returned for the given symbol: {symbol}')
            return None

        raw_data.pop('status', None)
        df = pd.DataFrame(raw_data['data'])
        df.columns.name = symbol
        df = utils.process_historical_chart_response(
            df=df,
            interval=str(source_interval) if is_intraday else interval_code,
            start_datetime=request_start_datetime,
            end_datetime=end_datetime,
        )
        if df is None:
            return None

        df = df.drop_duplicates(subset=['datetime'], keep='last').reset_index(drop=True)
        if aggregate_from_five_minutes:
            df = utils.aggregate_intraday_candles(
                df=df,
                interval=requested_minutes,
                start_datetime=start_datetime,
                end_datetime=end_datetime,
            )
        return df

    except Exception as e:
        print(f'FETCH ERROR! - {e}\n')
        return None



def __encode_token(token: str) -> str:
    try:
        raw_text = f"{token}-{datetime.now().strftime('%d%m%Y')}"
        b64_bytes = base64.b64encode(raw_text.encode('utf-8'))
        return urllib.parse.quote(b64_bytes.decode('utf-8'))
    except Exception as e:
        return token


def __normalize_interval(interval: int | str) -> int:
    """Convert a supported intraday interval in minutes to NSE seconds."""
    normalized = __normalize_historical_interval(interval)
    if normalized not in _SUPPORTED_INTRADAY_INTERVALS:
        raise ValueError(f"{interval!r} is not an intraday interval")
    return int(normalized) * 60


def __to_epoch_seconds(value: datetime, *, intraday: bool) -> int:
    """Encode datetimes consistently with NSE's chart API timezone convention."""
    if not isinstance(value, datetime):
        raise TypeError("start_datetime and end_datetime must be datetime objects")

    ist = ZoneInfo("Asia/Kolkata")
    local_value = value.replace(tzinfo=ist) if value.tzinfo is None else value.astimezone(ist)
    if intraday:
        # The intraday chart endpoint interprets epoch values as IST wall time.
        return int(local_value.replace(tzinfo=timezone.utc).timestamp())
    return int(local_value.timestamp())


def __get_script_token(symbol: str, 
                       segment: str | None = None, 
                       scrip_type: str | None = None) -> tuple | pd.DataFrame |  None:
    try:
        symbol = symbol.upper()
        segment_set = {'EQ', 'FO', 'IDX'}
        params = {
            'segment': segment if segment in segment_set else '',
            'symbol': symbol
        }

        resp = scraper.get_request(url=urls.search_token_url, params=params)
        data = resp.json()
        df = pd.DataFrame(data['data'])
        
        if scrip_type:
            if scrip_type in {'Equity', 'Index', 'Futures', 'Options'}:
                df = df[df['type'] == scrip_type]
                
        df['symbol'] = df['symbol'].str.rsplit('-', n=1).str[0]
        x = df[df['symbol'] == symbol]
        if not len(x):
            x = df[df['symbol'].str.startswith(symbol)]
        if not len(x):
            x = df[df['description'].str.contains(symbol)]
        
        symbol = x.iloc[0]['symbol']   
        token = x.iloc[0]['scripcode']
        type = x.iloc[0]['type']
        if token:
            token = __encode_token(token=token)
        return symbol, token, type
    
    except Exception as e:
        print(f'Could not find the token for the given symbol: {symbol}')
        return None
    