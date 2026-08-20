"""FastAPI wrapper for enx_playwright scraper.

Usage:
    uvicorn api:app --reload --host 0.0.0.0 --port 8000

Endpoints:
    POST /query - Query a single tracking number
    POST /query_batch - Query multiple tracking numbers
"""
from typing import Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from enx_playwright import query, query_multiple

app = FastAPI(
    title="Nippon Express Tracking API",
    description="API for querying Nippon Express tracking information via Playwright browser automation",
    version="1.0.0",
)


class SingleQueryRequest(BaseModel):
    """Request model for single tracking number query."""
    tracking_no: str = Field(..., description="Tracking number to query", example="NEC47440772")


class SingleQueryResponse(BaseModel):
    """Response model for single query."""
    tracking_number: str
    title: str
    no_data: bool
    search_information: Dict[str, str]
    tracking_information: Dict[str, str]
    flight_schedule: List[Dict[str, str]]
    events: List[Dict]


class BatchQueryRequest(BaseModel):
    """Request model for batch tracking number query."""
    tracking_numbers: List[str] = Field(
        ...,
        description="List of tracking numbers to query",
        example=["NEC47440772", "NEC47507563", "NEC47440750"]
    )


class BatchQueryResponse(BaseModel):
    """Response model for batch query."""
    results: List[SingleQueryResponse]
    total: int
    success_count: int


@app.get("/")
async def root():
    """Health check endpoint."""
    return {
        "message": "Nippon Express Tracking API",
        "docs": "/docs",
        "endpoints": ["/query", "/query_batch"]
    }


@app.post("/query", response_model=SingleQueryResponse)
async def query_single(request: SingleQueryRequest):
    """Query a single tracking number.

    - **tracking_no**: The tracking number to query (e.g., NEC47440772)
    """
    if not request.tracking_no or not request.tracking_no.strip():
        raise HTTPException(status_code=400, detail="tracking_no is required")

    try:
        result = await run_in_threadpool(query, request.tracking_no.strip(), headless=True)
        return SingleQueryResponse(
            tracking_number=result["tracking_number"],
            title=result["title"],
            no_data=result["no_data"],
            search_information=result["search_information"],
            tracking_information=result["tracking_information"],
            flight_schedule=result["flight_schedule"],
            events=result["events"],
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query failed: {str(e)}")


@app.post("/query_batch", response_model=BatchQueryResponse)
async def query_batch(request: BatchQueryRequest):
    """Query multiple tracking numbers in batch.

    - **tracking_numbers**: List of tracking numbers to query

    This endpoint reuses a single browser instance for all queries,
    making it more efficient than calling /query multiple times.
    """
    if not request.tracking_numbers:
        raise HTTPException(status_code=400, detail="tracking_numbers list is required")

    # Filter out empty strings
    tracking_nos = [tn.strip() for tn in request.tracking_numbers if tn and tn.strip()]
    if not tracking_nos:
        raise HTTPException(status_code=400, detail="tracking_numbers must contain at least one valid tracking number")

    try:
        results = await run_in_threadpool(query_multiple, tracking_nos, headless=True)

        success_count = sum(1 for r in results if not r.get("no_data", False))

        return BatchQueryResponse(
            results=[
                SingleQueryResponse(
                    tracking_number=r["tracking_number"],
                    title=r["title"],
                    no_data=r["no_data"],
                    search_information=r["search_information"],
                    tracking_information=r["tracking_information"],
                    flight_schedule=r["flight_schedule"],
                    events=r["events"],
                )
                for r in results
            ],
            total=len(results),
            success_count=success_count,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Batch query failed: {str(e)}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
