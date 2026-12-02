import { Injectable, NestMiddleware } from '@nestjs/common';
import { Request, Response, NextFunction } from 'express';
import { NodeSDK } from '@opentelemetry/sdk-node';
import { getNodeAutoInstrumentations } from '@opentelemetry/auto-instrumentations-node';
export const cloudGuardSdk = new NodeSDK({ instrumentations: [getNodeAutoInstrumentations()] });
cloudGuardSdk.start();
@Injectable()
export class CloudGuardMetricsMiddleware implements NestMiddleware {
  private requests=0; private exceptions=0;
  use(req: Request, res: Response, next: NextFunction) { this.requests++; res.on('finish',()=>{ if(res.statusCode>=500)this.exceptions++; }); next(); }
  // Export this.requests and this.exceptions every 30 seconds to POST /application/telemetry
  // with Authorization: Bearer <CLOUDGUARD_INSTRUMENTATION_TOKEN>.
}
