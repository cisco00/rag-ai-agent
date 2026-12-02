
import pandas as pd
import numpy as np
import logging
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)

class DataTransformer:
    """
    Handles data transformation and feature engineering operations on pandas DataFrames.
    """
    
    @staticmethod
    def apply_transformations(df: pd.DataFrame, operations: List[Dict[str, Any]]) -> pd.DataFrame:
        """
        Apply a sequence of transformations to the dataframe.
        
        Args:
            df: Input DataFrame
            operations: List of operation dictionaries
            
        Returns:
            Transformed DataFrame
        """
        for idx, op in enumerate(operations, start=1):
            op_type = op.get("type")
            try:
                if op_type == "filter":
                     df = DataTransformer._apply_filter(df, op)
                elif op_type == "drop_col":
                     df = df.drop(columns=[op["column"]])
                elif op_type == "rename_col":
                     df = df.rename(columns={op["column"]: op["new_name"]})
                elif op_type == "fill_na":
                     df = DataTransformer._fill_na(df, op)
                elif op_type == "change_type":
                     df = DataTransformer._change_type(df, op)
                elif op_type == "normalize":
                     df = DataTransformer._normalize(df, op)
                elif op_type == "encode":
                     df = DataTransformer._encode_variables(df, op)
                elif op_type == "feature_engineering":
                     df = DataTransformer._feature_engineering(df, op)
                elif op_type == "text_feature":
                     df = DataTransformer._text_features(df, op)
                elif op_type == "aggregate":
                     df = DataTransformer._aggregate_data(df, op)
                elif op_type == "clean":
                     df = DataTransformer._clean_data(df, op)
                # ── Phase 2 ops ──────────────────────────────────────────
                elif op_type == "sample":
                     df = DataTransformer._sample_rows(df, op)
                elif op_type == "regex_extract":
                     df = DataTransformer._regex_extract(df, op)
                elif op_type == "formula_col":
                     df = DataTransformer._formula_col(df, op)
                elif op_type == "pivot":
                     df = DataTransformer._pivot(df, op)
                elif op_type == "unpivot":
                     df = DataTransformer._unpivot(df, op)
                elif op_type in ("join", "union"):
                     # join/union require the second table already embedded in
                     # op["_right_df"] by the router; skip if not present here
                     right_df = op.get("_right_df")
                     if right_df is not None:
                         if op_type == "join":
                             df = DataTransformer._join(df, op, right_df)
                         else:
                             df = DataTransformer._union(df, op, right_df)
                     else:
                         logger.warning(f"Op '{op_type}' skipped: _right_df not embedded")
                # ── Phase 4 ops ──────────────────────────────────────────
                elif op_type == "drop_row":
                     df = DataTransformer._drop_row(df, op)
                else:
                    logger.warning(f"Unknown operation type: {op_type}")
            except Exception as e:
                # Re-raise with step number so callers can surface which step failed
                step_label = f"Step {idx} ({op_type})"
                # Avoid double-wrapping if the error already has step info
                msg = str(e)
                if msg.startswith("Step "):
                    raise
                logger.error(f"Error applying {step_label}: {e}")
                raise ValueError(f"{step_label}: {e}") from e
                
        return df

    @staticmethod
    def _apply_filter(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        col = op["column"]
        val = op["value"]
        # Accept both 'op' (backend canonical) and 'operator' (frontend form field)
        operator = op.get("op") or op.get("operator", "==")

        # Attempt numeric coercion so "100" filters numeric columns correctly
        try:
            val = float(val) if '.' in str(val) else int(val)
        except (ValueError, TypeError):
            pass

        if operator == ">":
            return df[df[col] > val]
        elif operator == "<":
            return df[df[col] < val]
        elif operator == "==":
            return df[df[col] == val]
        elif operator == "!=":
            return df[df[col] != val]
        elif operator == ">=":
            return df[df[col] >= val]
        elif operator == "<=":
            return df[df[col] <= val]
        return df

    @staticmethod
    def _change_type(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        col = op.get("column", "")
        if not col:
            raise ValueError("change_type requires a column to be selected")
        if col not in df.columns:
            raise ValueError(f"Column '{col}' not found in the data")
        new_type = op.get("new_type", "str")

        if new_type == "int":
            df[col] = pd.to_numeric(df[col], errors='coerce').astype('Int64')
        elif new_type == "float":
            df[col] = pd.to_numeric(df[col], errors='coerce')
        elif new_type == "str":
            df[col] = df[col].astype(str)
        elif new_type == "datetime":
            df[col] = pd.to_datetime(df[col], errors='coerce')
        elif new_type == "bool":
            # Convert via numeric first so NaN → False and non-zero → True
            numeric = pd.to_numeric(df[col], errors='coerce').fillna(0)
            df[col] = numeric.astype(bool)

        return df

    @staticmethod
    def _normalize(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """
        Apply normalization/scaling to one or more columns.
        Accepts 'column' (singular str) OR 'columns' (list of str).
        Methods: minmax/min-max, zscore/z-score, log, box-cox
        """
        # Accept both 'column' (singular) and 'columns' (array)
        raw = op.get("columns") or op.get("column")
        if not raw:
            logger.warning("normalize: no column(s) specified")
            return df
        cols: List[str] = [raw] if isinstance(raw, str) else list(raw)
        method = op.get("method", "minmax")

        for col in cols:
            if col not in df.columns:
                logger.warning(f"normalize: column '{col}' not in DataFrame, skipping")
                continue
            if not pd.api.types.is_numeric_dtype(df[col]):
                logger.warning(f"normalize: column '{col}' is not numeric, skipping")
                continue

            if method in ("minmax", "min-max"):
                min_val = df[col].min()
                max_val = df[col].max()
                if max_val - min_val != 0:
                    df[f"{col}_scaled"] = (df[col] - min_val) / (max_val - min_val)
                else:
                    df[f"{col}_scaled"] = 0

            elif method in ("zscore", "z-score"):
                mean_val = df[col].mean()
                std_val = df[col].std()
                if std_val != 0:
                    df[f"{col}_zscore"] = (df[col] - mean_val) / std_val
                else:
                    df[f"{col}_zscore"] = 0

            elif method == "log":
                epsilon = op.get("epsilon", 1e-6)
                df[f"{col}_log"] = np.log(df[col] + epsilon)

            elif method == "box-cox":
                from scipy import stats
                if (df[col] <= 0).any():
                    logger.warning(f"Box-Cox requires positive values. Skipping for {col}")
                else:
                    df[f"{col}_boxcox"], _ = stats.boxcox(df[col])

        return df

    @staticmethod
    def _encode_variables(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """
        Encode categorical variables.
        Methods: one-hot, label, binary (yes/no -> 1/0)
        """
        col = op["column"]
        method = op.get("method", "one-hot")
        
        if method in ("one-hot", "onehot"):
            # Limit number of categories to avoid explosion
            top_k = op.get("top_k", 10)
            dummies = pd.get_dummies(df[col], prefix=col)
            if len(dummies.columns) > top_k:
                 # Keep only top K categories
                 top_cats = df[col].value_counts().nlargest(top_k).index
                 df.loc[~df[col].isin(top_cats), col] = "Other"
                 dummies = pd.get_dummies(df[col], prefix=col)
            
            df = pd.concat([df, dummies], axis=1)
            
        elif method == "label":
            df[f"{col}_encoded"] = df[col].astype('category').cat.codes
            
        elif method == "binary":
            # Customized mapping for binary values
            true_val = op.get("true_value", "Yes")
            false_val = op.get("false_value", "No")
            # Create a mapping dictionary handling case insensitivity if needed
            mapping = {true_val: 1, false_val: 0}
            df[f"{col}_encoded"] = df[col].map(mapping).fillna(0).astype(int)
            
        return df

    @staticmethod
    def _feature_engineering(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """
        Create new features.
        Types: interaction, ratio, time_component
        """
        feat_type = op.get("feature_type")
        
        if feat_type == "interaction":
            col1 = op["column1"]
            col2 = op["column2"]
            operation = op.get("operation", "*")
            
            name = op.get("new_col_name", f"{col1}_{operation}_{col2}")
            
            if operation == "*":
                df[name] = df[col1] * df[col2]
            elif operation == "/":
                df[name] = df[col1] / df[col2].replace(0, np.nan)
            elif operation == "+":
                df[name] = df[col1] + df[col2]
            elif operation == "-":
                df[name] = df[col1] - df[col2]
                
        elif feat_type == "time_component":
            col = op.get("column", "")
            if not col:
                raise ValueError("time_component requires a 'column' to be selected")
            if col not in df.columns:
                raise ValueError(f"Column '{col}' not found in the data")
            component = op.get("component", "year")

            # Ensure proper type
            if not pd.api.types.is_datetime64_any_dtype(df[col]):
                df[col] = pd.to_datetime(df[col], errors='coerce')

            if component == "day":
                df[f"{col}_day"] = df[col].dt.day
            elif component == "month":
                df[f"{col}_month"] = df[col].dt.month
            elif component == "year":
                df[f"{col}_year"] = df[col].dt.year
            elif component == "dow":
                df[f"{col}_dow"] = df[col].dt.dayofweek
            elif component == "quarter":
                df[f"{col}_quarter"] = df[col].dt.quarter
            elif component == "hour":
                df[f"{col}_hour"] = df[col].dt.hour
            else:
                raise ValueError(f"Unknown time component: '{component}'")
                
        elif feat_type == "lag":
             col = op["column"]
             periods = op.get("periods", 1)
             sort_by = op.get("sort_by") # Optional sort column (e.g. date)
             
             if sort_by:
                 df = df.sort_values(sort_by)
                 
             df[f"{col}_lag_{periods}"] = df[col].shift(periods)
             
        return df

    @staticmethod
    def _text_features(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """
        Extract features from text.
        Methods: len, word_count, tfidf (basic)
        """
        col = op["column"]
        method = op.get("method", "len")
        
        if method == "len":
            df[f"{col}_len"] = df[col].astype(str).apply(len)
        elif method == "word_count":
            df[f"{col}_word_count"] = df[col].astype(str).apply(lambda x: len(x.split()))
        elif method == "tfidf":
            try:
                from sklearn.feature_extraction.text import TfidfVectorizer
                max_features = op.get("max_features", 10)
                
                # Fill NaNs
                text_data = df[col].fillna("").astype(str)
                
                tfidf = TfidfVectorizer(max_features=max_features, stop_words='english')
                tfidf_matrix = tfidf.fit_transform(text_data)
                
                # Create DataFrame from TF-IDF
                feature_names = tfidf.get_feature_names_out()
                tfidf_df = pd.DataFrame(
                    tfidf_matrix.toarray(), 
                    columns=[f"{col}_tfidf_{name}" for name in feature_names],
                    index=df.index
                )
                
                df = pd.concat([df, tfidf_df], axis=1)
                
            except ImportError:
                logger.error("scikit-learn not installed for TF-IDF")
            except Exception as e:
                logger.error(f"TF-IDF failed: {e}")
                
        return df

    @staticmethod
    def _aggregate_data(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """
        Aggregate data.
        Methods: groupby, resample
        """
        method = op.get("method", "groupby")
        
        if method == "groupby":
            group_cols = op.get("group_cols") # list of columns
            agg_dict = op.get("aggregations") # dict {col: [mean, sum], ...}
            
            if not group_cols or not agg_dict:
                return df
                
            grouped = df.groupby(group_cols).agg(agg_dict)
            
            # Flatten multi-index columns
            grouped.columns = ['_'.join(col).strip() for col in grouped.columns.values]
            grouped = grouped.reset_index()
            return grouped
            
        elif method == "resample":
             # Time-series resampling (e.g., Daily -> Monthly)
             date_col = op.get("date_col")
             freq = op.get("freq", "M") # D, W, M, Q, Y
             agg_dict = op.get("aggregations")
             
             if not date_col or not agg_dict:
                 return df
                 
             # Ensure date index
             df[date_col] = pd.to_datetime(df[date_col])
             resampled = df.set_index(date_col).resample(freq).agg(agg_dict)
             
             return resampled.reset_index()
             
        return df

    @staticmethod
    def _clean_data(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """
        Clean data.
        Methods: drop_duplicates, clean_text, remove_outliers
        """
        method = op.get("method", "drop_duplicates")
        
        if method == "drop_duplicates":
            subset = op.get("subset") # optional list of columns
            if subset and isinstance(subset, str):
                subset = [subset]
            df = df.drop_duplicates(subset=subset, keep='first')
            
        elif method == "clean_text":
            col = op["column"]
            clean_type = op.get("clean_type", "trim")
            
            # Ensure string type
            df[col] = df[col].astype(str)
            
            if clean_type == "trim":
                df[col] = df[col].str.strip()
            elif clean_type == "lower":
                 df[col] = df[col].str.lower()
            elif clean_type == "upper":
                 df[col] = df[col].str.upper()
            elif clean_type == "title":
                 df[col] = df[col].str.title()
            elif clean_type == "replace":
                 old_val = op.get("old_value", "")
                 new_val = op.get("new_value", "")
                 df[col] = df[col].str.replace(old_val, new_val, regex=False)
            elif clean_type == "remove_special":
                 # Remove anything that is not alphanumeric or whitespace
                 df[col] = df[col].str.replace(r'[^a-zA-Z0-9\s]', '', regex=True)
                 
        elif method == "remove_outliers":
             col = op["column"]
             outlier_method = op.get("outlier_method", "z-score")
             threshold = op.get("threshold", 3.0)
             
             if outlier_method == "z-score":
                 from scipy import stats
                 z_scores = np.abs(stats.zscore(df[col]))
                 df = df[z_scores < threshold]
                 
             elif outlier_method == "iqr":
                 Q1 = df[col].quantile(0.25)
                 Q3 = df[col].quantile(0.75)
                 IQR = Q3 - Q1
                 lower_bound = Q1 - 1.5 * IQR
                 upper_bound = Q3 + 1.5 * IQR
                 df = df[(df[col] >= lower_bound) & (df[col] <= upper_bound)]
                 
        return df

    @staticmethod
    def _fill_na(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """
        Fill missing values.
        Methods: value, mean, median, mode, weighted_mean, random
        """
        col = op.get("column") # Optional for 'value', required for others
        method = op.get("method", "value")
        
        # If no column specified, must be 'value' method (global fill)
        if not col:
             if method != "value":
                  logger.warning(f"Fill method {method} requires a column")
                  return df
             val = op.get("value")
             if val is not None:
                 return df.fillna(val)
             return df
             
        # Column specific fill
        if method == "value":
             val = op.get("value")
             if val is not None:
                 df[col] = df[col].fillna(val)
             
        elif method == "mean":
             if pd.api.types.is_numeric_dtype(df[col]):
                 df[col] = df[col].fillna(df[col].mean())
                 
        elif method == "median":
             if pd.api.types.is_numeric_dtype(df[col]):
                 df[col] = df[col].fillna(df[col].median())
                 
        elif method == "mode":
             if not df[col].mode().empty:
                 df[col] = df[col].fillna(df[col].mode()[0])
                 
        elif method == "weighted_mean":
             weight_col = op.get("weight_column")
             if weight_col and weight_col in df.columns and pd.api.types.is_numeric_dtype(df[col]):
                 # Calculate weighted mean ignoring NaNs
                 valid_mask = df[col].notna() & df[weight_col].notna()
                 if valid_mask.any():
                     wm = np.average(df.loc[valid_mask, col], weights=df.loc[valid_mask, weight_col])
                     df[col] = df[col].fillna(wm)
             else:
                 logger.warning(f"Weighted mean requires valid numeric weight column: {weight_col}")
                 
        elif method == "random":
             # Fill with random sampling from validation values
             non_na = df[col].dropna()
             if not non_na.empty:
                 na_count = df[col].isna().sum()
                 random_samples = np.random.choice(non_na, size=na_count, replace=True)
                 df.loc[df[col].isna(), col] = random_samples
                 
        return df

    # ── Phase 2 operations ────────────────────────────────────────────────────

    @staticmethod
    def _sample_rows(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """Random sample — n rows or a fraction."""
        method = op.get("method", "n")
        seed   = op.get("seed")
        rng    = int(seed) if seed is not None else None
        if method == "pct":
            frac = max(0.0, min(1.0, float(op.get("pct", 10)) / 100.0))
            return df.sample(frac=frac, random_state=rng).reset_index(drop=True)
        else:
            n = max(1, int(op.get("n", 100)))
            return df.sample(n=min(n, len(df)), random_state=rng).reset_index(drop=True)

    @staticmethod
    def _regex_extract(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """Extract first regex group from a text column into a new column."""
        col     = op.get("column", "")
        pattern = op.get("pattern", "")
        new_col = op.get("new_col") or f"{col}_extracted"
        group   = int(op.get("group", 0))   # 0 = whole match via expand=False + no group spec

        if col not in df.columns or not pattern:
            raise ValueError(f"regex_extract: column '{col}' or pattern missing")

        try:
            extracted = df[col].astype(str).str.extract(pattern, expand=True)
        except Exception as e:
            raise ValueError(f"regex_extract: bad pattern — {e}")

        if extracted.shape[1] == 0:
            df[new_col] = None
        elif group < extracted.shape[1]:
            df[new_col] = extracted.iloc[:, group]
        else:
            df[new_col] = extracted.iloc[:, 0]
        return df

    @staticmethod
    def _formula_col(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """
        Create a new column from an arithmetic expression evaluated with numexpr.

        Formula may reference existing numeric column names using standard arithmetic
        (+, -, *, /, **, %, comparison and bitwise operators) and numexpr math
        functions (sin, cos, log, exp, sqrt, abs, floor, ceil …).

        numexpr is used exclusively (never engine="python") because the Python
        engine allows arbitrary attribute access and function calls, making it
        equivalent to exec() with user-controlled input.  numexpr restricts
        evaluation to arithmetic and vectorised math — no attribute access, no
        imports, no builtins.

        Example: "revenue - cost"  →  new column = revenue minus cost
        """
        import re as _re

        col_name = (op.get("col_name") or "formula_col").strip()
        formula  = (op.get("formula") or "").strip()

        if not formula:
            raise ValueError("formula_col: formula is empty")

        # Validate the destination column name (safe identifier only).
        if not _re.match(r'^[A-Za-z_][A-Za-z0-9_ ]*$', col_name):
            raise ValueError(f"formula_col: invalid column name '{col_name}'")

        # Hard-reject patterns that are nonsensical in numexpr but indicate
        # an injection attempt — provides defence-in-depth before the engine sees them.
        _FORBIDDEN = ("__", "import", "exec", "eval", "open", "os.", "sys.",
                      "getattr", "setattr", "globals", "locals", "builtins")
        for tok in _FORBIDDEN:
            if tok in formula:
                raise ValueError(f"formula_col: forbidden token '{tok}' in formula")

        # Reject DataFrames whose column names contain special characters.
        # A column named e.g. "bad col!" could be used to smuggle forbidden
        # tokens past the blocklist via the local_dict namespace.
        _SAFE_COL_RE = _re.compile(r'^[A-Za-z_][A-Za-z0-9_ ]*$')
        for _c in df.columns:
            if not _SAFE_COL_RE.match(str(_c)):
                raise ValueError(
                    f"formula_col: invalid column name '{_c}' — "
                    "column names must match [A-Za-z_][A-Za-z0-9_ ]*"
                )

        # Only allow column names that are present in the DataFrame so the formula
        # cannot reference external names or shadow builtins.
        local_dict = {c: df[c] for c in df.columns}

        try:
            # engine="numexpr" restricts evaluation to vectorised arithmetic;
            # it raises ValueError / NotImplementedError for attribute access,
            # list comprehensions, lambdas, and function calls outside its whitelist.
            result = df.eval(formula, engine="numexpr", local_dict=local_dict)
        except ImportError:
            # numexpr not installed — refuse rather than fall back to Python engine.
            raise ValueError(
                "formula_col: numexpr is required for safe formula evaluation. "
                "Install it with: pip install numexpr"
            )
        except Exception as e:
            raise ValueError(f"formula_col: eval error — {e}")

        df = df.copy()
        df[col_name] = result
        return df

    @staticmethod
    def _pivot(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """Pivot: spread a categorical column's unique values into new columns."""
        index_col   = op.get("index_col", "")
        columns_col = op.get("columns_col", "")
        values_col  = op.get("values_col", "")
        agg_func    = op.get("agg_func", "mean")

        if not index_col or not columns_col or not values_col:
            raise ValueError("pivot: index_col, columns_col, and values_col are required")

        agg_map = {
            "mean": np.mean, "sum": np.sum, "count": len,
            "min": np.min,   "max": np.max, "first": "first",
        }
        fn = agg_map.get(agg_func, np.mean)

        pivoted = df.pivot_table(
            index=index_col,
            columns=columns_col,
            values=values_col,
            aggfunc=fn,
            observed=True,
        ).reset_index()

        # Flatten MultiIndex columns if present
        pivoted.columns = [
            str(c).strip() if isinstance(c, str) else "_".join(str(x) for x in c if x)
            for c in pivoted.columns
        ]
        return pivoted

    @staticmethod
    def _unpivot(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """Unpivot (melt): turn wide columns into long rows."""
        id_vars_raw    = op.get("id_vars", [])
        value_vars_raw = op.get("value_vars", [])
        var_name       = op.get("var_name", "variable")
        value_name     = op.get("value_name", "value")

        # Accept comma-separated strings or lists
        def _as_list(x):
            if isinstance(x, str):
                return [c.strip() for c in x.split(",") if c.strip()]
            return list(x) if x else []

        id_vars    = _as_list(id_vars_raw)
        value_vars = _as_list(value_vars_raw)

        if not id_vars and not value_vars:
            raise ValueError("unpivot: at least id_vars or value_vars must be set")

        return df.melt(
            id_vars=id_vars if id_vars else None,
            value_vars=value_vars if value_vars else None,
            var_name=var_name,
            value_name=value_name,
        )

    @staticmethod
    def _join(df: pd.DataFrame, op: Dict[str, Any], right_df: pd.DataFrame) -> pd.DataFrame:
        """Merge two DataFrames."""
        left_key  = op.get("left_key", "")
        right_key = op.get("right_key", left_key)
        how       = op.get("how", "inner")

        if how not in ("inner", "left", "right", "outer"):
            how = "inner"

        if not left_key or not right_key:
            raise ValueError("join: left_key and right_key are required")

        # Avoid duplicate non-key columns by suffixing
        return df.merge(right_df, left_on=left_key, right_on=right_key, how=how, suffixes=("", "_right"))

    @staticmethod
    def _union(df: pd.DataFrame, op: Dict[str, Any], right_df: pd.DataFrame) -> pd.DataFrame:
        """Stack two DataFrames vertically (UNION ALL or UNION DISTINCT)."""
        mode = op.get("mode", "all")  # "all" | "distinct"

        # Align columns: use intersection or union depending on mode
        strategy = op.get("column_strategy", "intersect")  # "intersect" | "union"
        if strategy == "intersect":
            common = [c for c in df.columns if c in right_df.columns]
            result = pd.concat([df[common], right_df[common]], ignore_index=True)
        else:
            result = pd.concat([df, right_df], ignore_index=True)

        if mode == "distinct":
            result = result.drop_duplicates()
        return result

    @staticmethod
    def _drop_row(df: pd.DataFrame, op: Dict[str, Any]) -> pd.DataFrame:
        """
        Drop rows according to mode:

        mode = "null"      — drop rows where `column` is null/NaN
                             if column is blank → drop rows with ANY null
        mode = "condition" — drop rows that MATCH the condition
                             (inverse of filter; uses same op/operator + value)
        mode = "empty_str" — drop rows where `column` is an empty string or whitespace
        mode = "outlier"   — drop rows where `column` value is beyond N std-deviations
        """
        mode   = op.get("mode", "null")
        column = op.get("column", "")

        if mode == "null":
            if column and column in df.columns:
                return df.dropna(subset=[column]).reset_index(drop=True)
            return df.dropna().reset_index(drop=True)

        elif mode == "condition":
            # Build the inverse-filter mask: drop rows WHERE condition IS TRUE
            operator = op.get("op") or op.get("operator", "==")
            value    = op.get("value", "")
            if not column or column not in df.columns:
                return df

            op_map = {
                ">":  "__gt__", "<":  "__lt__",
                "==": "__eq__", "!=": "__ne__",
                ">=": "__ge__", "<=": "__le__",
            }
            method = op_map.get(str(operator), "__eq__")
            try:
                val = float(value)
            except (TypeError, ValueError):
                val = str(value)

            # mask = rows that MATCH (these get DROPPED)
            match_mask = getattr(df[column], method)(val)
            return df[~match_mask].reset_index(drop=True)

        elif mode == "empty_str":
            if column and column in df.columns:
                mask = df[column].astype(str).str.strip() == ""
                return df[~mask].reset_index(drop=True)
            return df

        elif mode == "outlier":
            if column and column in df.columns:
                sigma = float(op.get("sigma", 3.0))
                col   = pd.to_numeric(df[column], errors="coerce")
                mean, std = col.mean(), col.std()
                if std == 0:
                    return df
                keep = (col - mean).abs() <= sigma * std
                return df[keep].reset_index(drop=True)
            return df

        return df
