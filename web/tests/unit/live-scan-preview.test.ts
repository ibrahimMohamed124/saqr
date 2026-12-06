import { describe, expect, it } from "vitest";
import { containRect, decodePreview, frameMoved, livePreviewEnabled } from "@/lib/live-scan-preview";

describe("live preview coordinate and movement guards", () => {
  it("maps landscape camera into a portrait viewfinder without stretching", () => {
    expect(containRect(400,600,1600,900)).toEqual({left:0,top:187.5,width:400,height:225});
    expect(containRect(600,400,900,1600)).toEqual({left:187.5,top:0,width:225,height:400});
    expect(containRect(0,400,900,1600)).toBeNull();
  });
  it("rejects substantial changes and tolerates tiny exposure noise", () => {
    const base = new Uint8Array(3600).fill(100);
    expect(frameMoved(base,new Uint8Array(3600).fill(102))).toBe(false);
    expect(frameMoved(base,new Uint8Array(3600).fill(110))).toBe(true);
    const moved=base.slice(); moved.fill(230,0,100);
    expect(frameMoved(base,moved)).toBe(true);
    expect(frameMoved(base,new Uint8Array(2))).toBe(true);
  });
  it("accepts only the bounded preliminary geometry and rejects fake statuses or boxes", () => {
    const box={field:"total_vat_fils",x:.7,y:.5,width:.2,height:.1};
    expect(decodePreview({status:"possible_mismatch",boxes:[box]}).boxes).toEqual([box]);
    expect(decodePreview({status:"insufficient",boxes:[]}).boxes).toEqual([]);
    expect(()=>decodePreview({status:"READY",boxes:[]})).toThrow();
    expect(()=>decodePreview({status:"no_hint",boxes:[box]})).toThrow();
    expect(()=>decodePreview({status:"possible_mismatch",boxes:[{...box,x:.9}]})).toThrow();
    expect(()=>decodePreview({status:"possible_mismatch",boxes:[{...box,field:"supplier.trn"}]})).toThrow();
  });
});


describe("live preview explicit feature gate", () => {
  it("defaults off and requires live API plus an explicit flag", () => {
    expect(livePreviewEnabled("live", undefined)).toBe(false);
    expect(livePreviewEnabled("live", "false")).toBe(false);
    expect(livePreviewEnabled("mock", "true")).toBe(false);
    expect(livePreviewEnabled("invalid", "true")).toBe(false);
    expect(livePreviewEnabled("live", "true")).toBe(true);
    expect(livePreviewEnabled(undefined, "true")).toBe(true);
  });
});
