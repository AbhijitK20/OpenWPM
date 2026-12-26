import { DataReceiver } from "./lib/data-receiver";
import { escapeLoneSurrogates, escapeString } from "./lib/string-utils";

const MAX_REQUESTS = 4096;

interface Request {
  visitId?: number | null;
  stack?: string;
}

/** Records the JS call stack that initiated each request. */
export class CallstackInstrument {
  private readonly dataReceiver: DataReceiver;
  private readonly requests = new Map<string, Request>();

  constructor(dataReceiver: DataReceiver) {
    this.dataReceiver = dataReceiver;
  }

  public async run(browserId: number) {
    // A request and its stack arrive in any order. The row belongs to the visit
    // of the http_requests row, which is made in the same event.
    browser.webRequest.onBeforeSendHeaders.addListener(
      ({ requestId }) => {
        const request = this.getRequest(requestId);
        // The next hop of a redirect has the same request id.
        if (request.visitId === undefined) {
          request.visitId = this.dataReceiver.getVisitId();
          this.save(browserId, requestId, request);
        }
      },
      { urls: ["<all_urls>"] },
    );
    browser.stackDump.onStackAvailable.addListener((requestId, stack) => {
      const request = this.getRequest(requestId);
      request.stack = stack;
      this.save(browserId, requestId, request);
    });
    await browser.stackDump.enable();
  }

  private getRequest(requestId: string): Request {
    let request = this.requests.get(requestId);
    if (!request) {
      request = {};
      this.requests.set(requestId, request);
      if (this.requests.size > MAX_REQUESTS) {
        this.requests.delete(this.requests.keys().next().value!);
      }
    }
    return request;
  }

  private save(browserId: number, requestId: string, request: Request) {
    if (request.visitId === undefined || request.stack === undefined) {
      return;
    }
    const record = {
      browser_id: browserId,
      request_id: Number(requestId),
      call_stack: escapeString(escapeLoneSurrogates(request.stack)),
    };
    delete request.stack;
    this.dataReceiver.saveRecord("callstacks", record, request.visitId);
  }
}
